from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import aiohttp
import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import (
    AuditLogEntry,
    Base,
    GuildCaseCounter,
    GuildWarningPolicy,
    ModerationCase,
)
from calypsa.moderation import ModerationError, ModerationService


class FakeRole:
    def __init__(self, position: int):
        self.position = position

    def __le__(self, other):
        return self.position <= other.position


def _warning_context():
    guild_id, actor_id, target_id, bot_id = 1100, 1101, 1102, 1103
    bot = SimpleNamespace(
        id=bot_id,
        top_role=FakeRole(100),
        guild_permissions=discord.Permissions(moderate_members=True),
    )
    guild = SimpleNamespace(id=guild_id, owner_id=actor_id, me=bot)
    actor = SimpleNamespace(
        id=actor_id,
        guild=guild,
        guild_permissions=discord.Permissions(moderate_members=True),
    )
    return guild, actor, SimpleNamespace(
        id=target_id,
        guild=guild,
        top_role=FakeRole(10),
    )


async def _seed_warning_threshold(session, guild_id: int, actor_id: int, target_id: int):
    now = datetime.now(UTC)
    session.add(GuildWarningPolicy(
        guild_id=guild_id,
        enabled=True,
        threshold=2,
        window_seconds=30 * 86400,
        timeout_seconds=600,
        updated_by=actor_id,
    ))
    session.add(GuildCaseCounter(guild_id=guild_id, last_case_number=2))
    session.add_all([
        ModerationCase(
            guild_id=guild_id, case_number=1, target_user_id=target_id,
            moderator_user_id=actor_id, action="warn", reason="First warning",
            status="completed", created_at=now - timedelta(minutes=2),
        ),
        ModerationCase(
            guild_id=guild_id, case_number=2, target_user_id=target_id,
            moderator_user_id=actor_id, action="warn", reason="Second warning",
            status="completed", created_at=now - timedelta(minutes=1),
        ),
    ])
    await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        discord.HTTPException(
            SimpleNamespace(status=503, reason="Service Unavailable", headers={}),
            {"message": "temporary Discord error"},
        ),
        discord.HTTPException(
            SimpleNamespace(status=408, reason="Request Timeout", headers={}),
            {"message": "Discord request timed out"},
        ),
        asyncio.TimeoutError(),
        aiohttp.ClientError("connection reset"),
    ],
    ids=["http-503", "http-408", "async-timeout", "transport-error"],
)
async def test_ambiguous_warning_escalation_is_unknown_and_never_automatically_replayed(error):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild, actor, target = _warning_context()
        calls = 0

        async def timeout(duration, *, reason):
            nonlocal calls
            calls += 1
            raise error

        target.timeout = timeout
        async with sessions() as session:
            await _seed_warning_threshold(session, guild.id, actor.id, target.id)
            service = ModerationService(session)

            async def allocate_case_number(_guild_id):
                return 3

            service._next_case_number = allocate_case_number
            await service._maybe_apply_warning_escalation(guild, actor, target)
            await service._maybe_apply_warning_escalation(guild, actor, target)

            cases = list((await session.scalars(select(ModerationCase).where(
                ModerationCase.guild_id == guild.id,
                ModerationCase.target_user_id == target.id,
                ModerationCase.action == "timeout",
            ))).all())
            assert len(cases) == 1
            assert cases[0].status == "unknown"
            assert calls == 1

            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.target_id == target.id,
                AuditLogEntry.event_type == "moderation_warning_escalation",
            ))).all())
            assert len(events) == 1
            assert events[0].details["status"] == "unknown"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden", headers={}),
            {"message": "Missing permission"},
        ),
        discord.NotFound(
            SimpleNamespace(status=404, reason="Not Found", headers={}),
            {"message": "Target not found"},
        ),
        discord.HTTPException(
            SimpleNamespace(status=403, reason="Forbidden", headers={}),
            {"message": "Missing permission"},
        ),
    ],
    ids=["forbidden", "not-found", "http-403"],
)
async def test_definitive_warning_escalation_http_rejection_is_failed(error):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild, actor, target = _warning_context()

        async def timeout(duration, *, reason):
            raise error

        target.timeout = timeout
        async with sessions() as session:
            await _seed_warning_threshold(session, guild.id, actor.id, target.id)
            service = ModerationService(session)

            async def allocate_case_number(_guild_id):
                return 3

            service._next_case_number = allocate_case_number
            await service._maybe_apply_warning_escalation(guild, actor, target)
            case = await session.scalar(select(ModerationCase).where(
                ModerationCase.guild_id == guild.id,
                ModerationCase.target_user_id == target.id,
                ModerationCase.action == "timeout",
            ))
            assert case is not None
            assert case.status == "failed"
    finally:
        await engine.dispose()
