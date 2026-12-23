from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, GuildSecuritySettings, SecurityAllowlist
from calypsa.security_monitor import SecurityError, SecurityService


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(SecurityAllowlist).where(SecurityAllowlist.guild_id == guild_id))
        await session.execute(delete(GuildSecuritySettings).where(GuildSecuritySettings.guild_id == guild_id))


async def test_concurrent_security_setting_updates_merge_without_lost_fields():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_701
    actor_id = guild_id + 1

    async def configure_raid():
        async with session_factory() as session:
            await SecurityService(session).configure_raid(
                guild_id, actor_id, threshold=25, window=20,
            )

    async def configure_anti_nuke():
        async with session_factory() as session:
            await SecurityService(session).configure_anti_nuke(
                guild_id, actor_id, enabled=True, threshold=4, window=12,
            )

    try:
        await _clear_guild(session_factory, guild_id)
        await asyncio.wait_for(asyncio.gather(
            configure_raid(),
            configure_anti_nuke(),
        ), timeout=15)

        async with session_factory() as session:
            settings = await session.get(GuildSecuritySettings, guild_id)
            assert settings is not None
            assert settings.raid_join_threshold == 25
            assert settings.raid_window_seconds == 20
            assert settings.anti_nuke_enabled is True
            assert settings.nuke_action_threshold == 4
            assert settings.nuke_window_seconds == 12
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type.in_([
                    "security_raid_config_updated",
                    "security_anti_nuke_config_updated",
                ]),
            ))).all())
            assert len(events) == 2
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_security_allowlist_adds_return_one_clean_duplicate_error():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_711
    actor_id = guild_id + 1
    user_id = guild_id + 2

    async def add_member():
        async with session_factory() as session:
            await SecurityService(session).add_allowlist(
                guild_id, user_id, actor_id, reason="approved",
            )

    try:
        await _clear_guild(session_factory, guild_id)
        results = await asyncio.wait_for(asyncio.gather(
            add_member(), add_member(), return_exceptions=True,
        ), timeout=15)
        successes = [result for result in results if result is None]
        errors = [result for result in results if isinstance(result, BaseException)]
        assert len(successes) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], SecurityError)
        assert "already on the security allowlist" in str(errors[0])

        async with session_factory() as session:
            members = list((await session.scalars(select(SecurityAllowlist).where(
                SecurityAllowlist.guild_id == guild_id,
                SecurityAllowlist.user_id == user_id,
            ))).all())
            assert len(members) == 1
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "security_allowlist_member_added",
                AuditLogEntry.target_id == user_id,
            ))).all())
            assert len(events) == 1
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
