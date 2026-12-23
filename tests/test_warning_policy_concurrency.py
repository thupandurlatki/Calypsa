from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, GuildWarningPolicy
from calypsa.moderation import ModerationService


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(GuildWarningPolicy).where(
            GuildWarningPolicy.guild_id == guild_id,
        ))


async def test_concurrent_first_warning_policy_configurations_create_one_row_and_audit_both_updates():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_521
    actor_id = guild_id + 1
    guild = SimpleNamespace(id=guild_id, owner_id=actor_id)
    owner = SimpleNamespace(id=actor_id, guild=guild)

    async def configure(threshold: int, timeout_minutes: int) -> None:
        async with session_factory() as session:
            await ModerationService(session).configure_warning_policy(
                guild,
                owner,
                enabled=True,
                threshold=threshold,
                window_days=14,
                timeout_minutes=timeout_minutes,
            )

    try:
        await _clear_guild(session_factory, guild_id)
        await asyncio.wait_for(asyncio.gather(
            configure(3, 600),
            configure(4, 900),
        ), timeout=15)

        async with session_factory() as session:
            policy = await session.get(GuildWarningPolicy, guild_id)
            assert policy is not None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "moderation_warning_policy_configured",
            ).order_by(AuditLogEntry.id))).all())
            assert len(events) == 2

            final = events[-1].details
            assert policy.enabled is final["enabled"]
            assert policy.threshold == final["threshold"]
            assert policy.window_seconds == final["window_days"] * 86400
            assert policy.timeout_seconds == final["timeout_minutes"] * 60

            # The serialized second writer must see the first committed row,
            # not independently attempt to insert a duplicate primary key.
            assert events[0].details["previous"] is None
            assert events[1].details["previous"] is not None
            assert events[1].details["previous"]["threshold"] == events[0].details["threshold"]
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
