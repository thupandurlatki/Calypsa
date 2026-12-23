from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import (
    AuditLogEntry,
    GuildQuarantineSettings,
    QuarantineRecord,
)
from calypsa.security import QuarantineService


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(QuarantineRecord).where(QuarantineRecord.guild_id == guild_id))
        await session.execute(delete(GuildQuarantineSettings).where(
            GuildQuarantineSettings.guild_id == guild_id
        ))


class FakeRole:
    def __init__(self, role_id: int):
        self.id = role_id

    def __ge__(self, other):
        return False


async def test_concurrent_quarantine_join_events_assign_role_once():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_401
    user_id = 8_000_000_000_000_000_402
    role_id = 8_000_000_000_000_000_403
    started = asyncio.Event()
    continue_assignment = asyncio.Event()
    assignments: list[int] = []

    role = FakeRole(role_id)
    bot_role = FakeRole(role_id + 1)
    bot_member = SimpleNamespace(
        top_role=bot_role,
        guild_permissions=SimpleNamespace(manage_roles=True),
    )
    guild = SimpleNamespace(
        id=guild_id,
        owner_id=guild_id + 10,
        me=bot_member,
        get_role=lambda value: role if value == role_id else None,
    )
    async def add_roles(_role, *, reason):
        assignments.append(_role.id)
        started.set()
        await continue_assignment.wait()

    member = SimpleNamespace(
        id=user_id,
        guild=guild,
        bot=False,
        created_at=datetime.now(UTC) - timedelta(days=1),
        add_roles=add_roles,
    )
    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            session.add(GuildQuarantineSettings(
                guild_id=guild_id,
                quarantine_role_id=role_id,
                min_account_age_days=30,
                enabled=True,
            ))

        async def attempt() -> bool:
            async with session_factory() as session:
                return await QuarantineService(session).quarantine_if_new(member)

        first = asyncio.create_task(attempt())
        await asyncio.wait_for(started.wait(), timeout=10)
        second_result = await attempt()
        continue_assignment.set()
        first_result = await first

        assert first_result is True
        assert second_result is False
        assert assignments == [role_id]

        async with session_factory() as session:
            stored = await session.scalar(select(QuarantineRecord).where(
                QuarantineRecord.guild_id == guild_id,
                QuarantineRecord.user_id == user_id,
            ))
            assert stored is not None
            assert stored.status == "active"
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.target_id == user_id,
            ).order_by(AuditLogEntry.id))).all())
            assert [event.event_type for event in events] == [
                "member_quarantine_started",
                "member_quarantined",
            ]
    finally:
        continue_assignment.set()
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
