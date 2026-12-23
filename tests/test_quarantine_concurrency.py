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
        # The first call holds the member row lock through the Discord side
        # effect. Start the duplicate concurrently, but do not await it until
        # after the first call has committed its terminal state.
        second = asyncio.create_task(attempt())
        await asyncio.sleep(0.2)
        assert assignments == [role_id]
        continue_assignment.set()
        first_result, second_result = await asyncio.gather(first, second)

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


async def test_quarantine_release_waits_for_in_flight_role_assignment():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_411
    user_id = 8_000_000_000_000_000_412
    role_id = 8_000_000_000_000_000_413
    started = asyncio.Event()
    continue_assignment = asyncio.Event()
    removal_started = asyncio.Event()
    member_roles: list[FakeRole] = []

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
        member_roles.append(_role)
        started.set()
        await continue_assignment.wait()

    async def remove_roles(_role, *, reason):
        removal_started.set()
        if _role in member_roles:
            member_roles.remove(_role)

    actor = SimpleNamespace(id=guild.owner_id, guild=guild)
    member = SimpleNamespace(
        id=user_id,
        guild=guild,
        bot=False,
        roles=member_roles,
        created_at=datetime.now(UTC) - timedelta(days=1),
        add_roles=add_roles,
        remove_roles=remove_roles,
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

        async def quarantine_attempt() -> bool:
            async with session_factory() as session:
                return await QuarantineService(session).quarantine_if_new(member)

        async def release_attempt() -> None:
            async with session_factory() as session:
                await QuarantineService(session).release(guild, actor, member)

        quarantine_task = asyncio.create_task(quarantine_attempt())
        await asyncio.wait_for(started.wait(), timeout=10)
        release_task = asyncio.create_task(release_attempt())

        # release() must be blocked on the durable quarantine row until the
        # role assignment has a committed terminal outcome.
        await asyncio.sleep(0.2)
        assert not removal_started.is_set()
        continue_assignment.set()

        assert await asyncio.wait_for(quarantine_task, timeout=10) is True
        await asyncio.wait_for(release_task, timeout=10)
        assert removal_started.is_set()
        assert member_roles == []

        async with session_factory() as session:
            stored = await session.scalar(select(QuarantineRecord).where(
                QuarantineRecord.guild_id == guild_id,
                QuarantineRecord.user_id == user_id,
            ))
            assert stored is not None
            assert stored.status == "released"
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.target_id == user_id,
            ).order_by(AuditLogEntry.id))).all())
            assert [event.event_type for event in events] == [
                "member_quarantine_started",
                "member_quarantined",
                "member_quarantine_released",
            ]
    finally:
        continue_assignment.set()
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_quarantine_configure_and_disable_are_serialized_by_guild():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_571
    actor_id = guild_id + 1
    old_role_id = guild_id + 2
    new_role_id = guild_id + 3

    class ConfigRole:
        def __init__(self, role_id: int, guild):
            self.id = role_id
            self.guild = guild
            self.managed = False

        def is_default(self):
            return False

        def __ge__(self, other):
            return False

    guild = SimpleNamespace(id=guild_id, owner_id=actor_id)
    actor = SimpleNamespace(
        id=actor_id,
        guild=guild,
        top_role=object(),
    )
    bot_member = SimpleNamespace(
        top_role=object(),
        guild_permissions=SimpleNamespace(manage_roles=True),
    )
    guild.me = bot_member
    new_role = ConfigRole(new_role_id, guild)

    async def configure():
        async with session_factory() as session:
            await QuarantineService(session).configure(
                guild, actor, new_role, min_age_days=30,
            )

    async def disable():
        async with session_factory() as session:
            await QuarantineService(session).disable(guild, actor)

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            session.add(GuildQuarantineSettings(
                guild_id=guild_id,
                quarantine_role_id=old_role_id,
                min_account_age_days=7,
                enabled=True,
            ))

        await asyncio.wait_for(asyncio.gather(configure(), disable()), timeout=15)

        async with session_factory() as session:
            settings = await session.get(GuildQuarantineSettings, guild_id)
            assert settings is not None
            assert settings.quarantine_role_id == new_role_id
            assert settings.min_account_age_days == 30

            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type.in_([
                    "quarantine_configured",
                    "quarantine_screening_disabled",
                ]),
            ).order_by(AuditLogEntry.id))).all())
            assert [event.event_type for event in events] in (
                ["quarantine_configured", "quarantine_screening_disabled"],
                ["quarantine_screening_disabled", "quarantine_configured"],
            )
            # The final committed configuration must match the last serialized
            # audit event rather than an update based on stale settings.
            assert settings.enabled is (events[-1].event_type == "quarantine_configured")
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
