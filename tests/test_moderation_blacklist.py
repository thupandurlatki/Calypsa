from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, Base, ModerationBlacklist
from calypsa.moderation_blacklist import ModerationBlacklistService


@pytest.mark.asyncio
async def test_blacklist_add_updates_existing_row_and_remove_is_idempotent():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = ModerationBlacklistService(session)
            item = await service.add(100, 200, "  spam  ", 300)
            assert item.reason == "spam"
            updated = await service.add(100, 200, "abuse", 301)
            assert updated.id == item.id
            assert updated.reason == "abuse"
            assert updated.added_by == 301
            assert await service.get(100, 200) is not None
            assert await service.remove(100, 200, 302) is True
            assert await service.remove(100, 200, 302) is False
            assert await service.get(100, 200) is None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type.in_([
                    "moderation_blacklist_add", "moderation_blacklist_remove",
                ]),
            ).order_by(AuditLogEntry.id))).all())
            assert len(events) == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("guild_id", "user_id", "reason", "actor_id"),
    [
        (True, 200, "reason", 300),
        (100, False, "reason", 300),
        (100, 200, "reason", 0),
        (100, 200, None, 300),
        (100, 200, "   ", 300),
        (100, 200, "x" * 1001, 300),
    ],
)
async def test_blacklist_add_rejects_malformed_inputs_before_database_access(
    guild_id, user_id, reason, actor_id,
):
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalar = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    with pytest.raises(ValueError):
        await ModerationBlacklistService(session).add(
            guild_id, user_id, reason, actor_id,
        )

    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_blacklist_list_rejects_coercible_and_out_of_range_page_sizes_before_query():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalars = AsyncMock()
    service = ModerationBlacklistService(session)
    for limit in (True, False, 1.5, "25", 0, 101):
        with pytest.raises(ValueError, match="page size"):
            await service.list(100, limit=limit)
    session.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_blacklist_ids_are_validated_before_database_access():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalar = AsyncMock()
    session.scalars = AsyncMock()
    service = ModerationBlacklistService(session)
    with pytest.raises(ValueError, match="Guild ID"):
        await service.get(True, 200)
    with pytest.raises(ValueError, match="Member ID"):
        await service.get(100, "200")
    with pytest.raises(ValueError, match="Guild ID"):
        await service.list(0)
    session.scalar.assert_not_awaited()
    session.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_blacklist_updates_keep_one_row_and_audit_each_serialized_change():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_761
    user_id = guild_id + 1

    async def add(reason: str, actor_id: int):
        async with sessions() as session:
            return await ModerationBlacklistService(session).add(
                guild_id, user_id, reason, actor_id,
            )

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(ModerationBlacklist).where(ModerationBlacklist.guild_id == guild_id))

        await asyncio.wait_for(asyncio.gather(
            add("first reason", guild_id + 2),
            add("second reason", guild_id + 3),
        ), timeout=15)

        async with sessions() as session:
            rows = list((await session.scalars(select(ModerationBlacklist).where(
                ModerationBlacklist.guild_id == guild_id,
                ModerationBlacklist.user_id == user_id,
            ))).all())
            assert len(rows) == 1
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "moderation_blacklist_add",
                AuditLogEntry.target_id == user_id,
            ).order_by(AuditLogEntry.id))).all())
            assert len(events) == 2
            assert rows[0].reason == events[-1].details["reason"]
            assert rows[0].added_by == events[-1].actor_id
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(ModerationBlacklist).where(ModerationBlacklist.guild_id == guild_id))
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_blacklist_add_and_remove_resolve_to_serial_final_state():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_771
    user_id = guild_id + 1

    async def add():
        async with sessions() as session:
            await ModerationBlacklistService(session).add(
                guild_id, user_id, "race", guild_id + 2,
            )

    async def remove():
        async with sessions() as session:
            return await ModerationBlacklistService(session).remove(
                guild_id, user_id, guild_id + 3,
            )

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(ModerationBlacklist).where(ModerationBlacklist.guild_id == guild_id))

        results = await asyncio.wait_for(asyncio.gather(add(), remove()), timeout=15)
        assert len(results) == 2
        async with sessions() as session:
            stored = await session.scalar(select(ModerationBlacklist).where(
                ModerationBlacklist.guild_id == guild_id,
                ModerationBlacklist.user_id == user_id,
            ))
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.target_id == user_id,
                AuditLogEntry.event_type.in_([
                    "moderation_blacklist_add", "moderation_blacklist_remove",
                ]),
            ).order_by(AuditLogEntry.id))).all())
            assert [event.event_type for event in events] in (
                ["moderation_blacklist_add", "moderation_blacklist_remove"],
                ["moderation_blacklist_remove", "moderation_blacklist_add"],
            )
            assert (stored is None) is (events[-1].event_type == "moderation_blacklist_remove")
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(ModerationBlacklist).where(ModerationBlacklist.guild_id == guild_id))
        await engine.dispose()
