from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import discord
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import (
    AuditLogEntry,
    GuildCaseCounter,
    GuildWarningPolicy,
    ModerationCase,
)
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
        await session.execute(delete(ModerationCase).where(ModerationCase.guild_id == guild_id))
        await session.execute(delete(GuildWarningPolicy).where(GuildWarningPolicy.guild_id == guild_id))
        await session.execute(delete(GuildCaseCounter).where(GuildCaseCounter.guild_id == guild_id))


class FakeRole:
    def __init__(self, position: int):
        self.position = position

    def __le__(self, other):
        return self.position <= other.position


async def test_concurrent_warning_escalations_create_one_timeout_case_and_side_effect():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_501
    target_id = 8_000_000_000_000_000_502
    actor_id = 8_000_000_000_000_000_503
    bot_id = 8_000_000_000_000_000_504
    started = asyncio.Event()
    continue_timeout = asyncio.Event()
    timeout_calls: list[int] = []

    bot_member = SimpleNamespace(
        id=bot_id,
        top_role=FakeRole(100),
        guild_permissions=discord.Permissions(moderate_members=True),
    )
    guild = SimpleNamespace(id=guild_id, owner_id=actor_id, me=bot_member)
    actor = SimpleNamespace(
        id=actor_id,
        guild=guild,
        guild_permissions=discord.Permissions(moderate_members=True),
    )

    async def timeout(duration, *, reason):
        timeout_calls.append(int(duration.total_seconds()))
        started.set()
        await continue_timeout.wait()

    target = SimpleNamespace(
        id=target_id,
        guild=guild,
        top_role=FakeRole(10),
        timeout=timeout,
    )

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            session.add(GuildWarningPolicy(
                guild_id=guild_id,
                enabled=True,
                threshold=2,
                window_seconds=30 * 86400,
                timeout_seconds=600,
                updated_by=actor_id,
            ))
            session.add(GuildCaseCounter(guild_id=guild_id, last_case_number=2))
            now = datetime.now(UTC)
            session.add_all([
                ModerationCase(
                    guild_id=guild_id,
                    case_number=1,
                    target_user_id=target_id,
                    moderator_user_id=actor_id,
                    action="warn",
                    reason="First warning",
                    status="completed",
                    created_at=now - timedelta(minutes=2),
                ),
                ModerationCase(
                    guild_id=guild_id,
                    case_number=2,
                    target_user_id=target_id,
                    moderator_user_id=actor_id,
                    action="warn",
                    reason="Second warning",
                    status="completed",
                    created_at=now - timedelta(minutes=1),
                ),
            ])

        async def attempt_escalation() -> None:
            async with session_factory() as session:
                await ModerationService(session)._maybe_apply_warning_escalation(
                    guild, actor, target,
                )

        first = asyncio.create_task(attempt_escalation())
        await asyncio.wait_for(started.wait(), timeout=10)
        second = asyncio.create_task(attempt_escalation())

        # The first caller has committed a pending timeout case before touching
        # Discord. The second must observe that row and not repeat the side effect.
        await asyncio.sleep(0.2)
        assert len(timeout_calls) == 1
        continue_timeout.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=10)

        async with session_factory() as session:
            timeouts = list((await session.scalars(select(ModerationCase).where(
                ModerationCase.guild_id == guild_id,
                ModerationCase.target_user_id == target_id,
                ModerationCase.action == "timeout",
                ModerationCase.reason.like("Automatic warning escalation%"),
            ))).all())
            assert len(timeouts) == 1
            assert timeouts[0].status == "completed"
            assert timeout_calls == [600]
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.target_id == target_id,
                AuditLogEntry.event_type == "moderation_warning_escalation",
            ))).all())
            assert len(events) == 1
    finally:
        continue_timeout.set()
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_warning_escalation_waits_for_concurrent_policy_disable_before_reading_policy():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_531
    target_id = guild_id + 1
    actor_id = guild_id + 2
    bot_id = guild_id + 3
    policy_locked = asyncio.Event()
    finish_policy_update = asyncio.Event()
    timeout_calls: list[int] = []

    class FakeRole:
        def __init__(self, position: int):
            self.position = position
        def __le__(self, other):
            return self.position <= other.position

    bot_member = SimpleNamespace(
        id=bot_id,
        top_role=FakeRole(100),
        guild_permissions=discord.Permissions(moderate_members=True),
    )
    guild = SimpleNamespace(id=guild_id, owner_id=actor_id, me=bot_member)
    actor = SimpleNamespace(
        id=actor_id,
        guild=guild,
        guild_permissions=discord.Permissions(moderate_members=True),
    )

    async def timeout(duration, *, reason):
        timeout_calls.append(int(duration.total_seconds()))

    target = SimpleNamespace(
        id=target_id, guild=guild, top_role=FakeRole(10), timeout=timeout,
    )

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            session.add(GuildWarningPolicy(
                guild_id=guild_id,
                enabled=True,
                threshold=2,
                window_seconds=30 * 86400,
                timeout_seconds=600,
                updated_by=actor_id,
            ))
            session.add(GuildCaseCounter(guild_id=guild_id, last_case_number=2))
            now = datetime.now(UTC)
            session.add_all([
                ModerationCase(
                    guild_id=guild_id, case_number=1, target_user_id=target_id,
                    moderator_user_id=actor_id, action="warn", reason="First",
                    status="completed", created_at=now - timedelta(minutes=2),
                ),
                ModerationCase(
                    guild_id=guild_id, case_number=2, target_user_id=target_id,
                    moderator_user_id=actor_id, action="warn", reason="Second",
                    status="completed", created_at=now - timedelta(minutes=1),
                ),
            ])

        async def disable_policy_under_lock():
            async with session_factory() as session, session.begin():
                service = ModerationService(session)
                await service._serialize_warning_policy_configuration(guild_id)
                policy = await session.get(GuildWarningPolicy, guild_id)
                assert policy is not None
                policy.enabled = False
                policy_locked.set()
                await finish_policy_update.wait()

        async def attempt_escalation():
            async with session_factory() as session:
                await ModerationService(session)._maybe_apply_warning_escalation(
                    guild, actor, target,
                )

        update_task = asyncio.create_task(disable_policy_under_lock())
        await asyncio.wait_for(policy_locked.wait(), timeout=10)
        escalation_task = asyncio.create_task(attempt_escalation())
        await asyncio.sleep(0.2)
        assert not escalation_task.done()
        assert timeout_calls == []

        finish_policy_update.set()
        await asyncio.wait_for(update_task, timeout=10)
        await asyncio.wait_for(escalation_task, timeout=10)
        assert timeout_calls == []

        async with session_factory() as session:
            policy = await session.get(GuildWarningPolicy, guild_id)
            assert policy is not None and policy.enabled is False
            timeout_cases = list((await session.scalars(select(ModerationCase).where(
                ModerationCase.guild_id == guild_id,
                ModerationCase.target_user_id == target_id,
                ModerationCase.action == "timeout",
            ))).all())
            assert timeout_cases == []
    finally:
        finish_policy_update.set()
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
