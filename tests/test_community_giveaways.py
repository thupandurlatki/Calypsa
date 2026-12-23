from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import AuditLogEntry, Base, CommunityGiveaway


@pytest.mark.asyncio
async def test_giveaway_lookup_rejects_malformed_identifiers_before_database_access():
    session = Mock()
    session.scalar = AsyncMock()
    service = CommunityWorkflowService(session)

    invalid_calls = [
        lambda: service.giveaway(True, 1),
        lambda: service.giveaway(1, True),
        lambda: service.giveaway(0, 1),
        lambda: service.giveaway(1, 0),
        lambda: service.giveaway(-1, 1),
        lambda: service.giveaway(1, -1),
        lambda: service.giveaway("1", 1),
        lambda: service.giveaway(1, "1"),
        lambda: service.giveaway(9_223_372_036_854_775_808, 1),
        lambda: service.giveaway(1, 2_147_483_648),
    ]
    for operation in invalid_calls:
        with pytest.raises(ValueError):
            await operation()

    session.scalar.assert_not_awaited()


@pytest.mark.asyncio
async def test_giveaway_creation_validates_types_and_bounds_before_database_access():
    session = Mock()
    session.scalar = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()
    service = CommunityWorkflowService(session)

    invalid_calls = [
        lambda: service.create_giveaway(True, 2, 3, 4, "prize", 1, timedelta(hours=1)),
        lambda: service.create_giveaway(1, "2", 3, 4, "prize", 1, timedelta(hours=1)),
        lambda: service.create_giveaway(1, 2, 3, 4, "prize", True, timedelta(hours=1)),
        lambda: service.create_giveaway(1, 2, 3, 4, "prize", 1.5, timedelta(hours=1)),
        lambda: service.create_giveaway(1, 2, 3, 4, "prize", 1, 3600),
        lambda: service.create_giveaway(1, 2, 3, 4, " ", 1, timedelta(hours=1)),
        lambda: service.create_giveaway(1, 2, 3, 4, "prize", 1, timedelta(seconds=30)),
    ]
    for operation in invalid_calls:
        with pytest.raises(ValueError):
            await operation()

    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_giveaway_duplicate_message_returns_clean_error():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            first = await service.create_giveaway(
                100, 200, 300, 400, "Prize", 2, timedelta(hours=1),
            )
            with pytest.raises(ValueError, match="already registered"):
                await service.create_giveaway(
                    100, 201, 300, 401, "Duplicate", 1, timedelta(hours=1),
                )
            stored = await session.scalar(select(CommunityGiveaway).where(
                CommunityGiveaway.message_id == 300,
            ))
            assert stored is not None
            assert stored.id == first.id
            assert stored.prize == "Prize"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_giveaway_due_page_rejects_invalid_limit_and_cursor_before_query():
    session = Mock()
    session.scalars = AsyncMock()
    service = CommunityWorkflowService(session)
    for limit in (True, False, 1.5, "10", 0, 501):
        with pytest.raises(ValueError, match="page size"):
            await service.due_giveaways(limit=limit)
    for cursor in (
        (datetime.now(), 1),
        (datetime.now(UTC), True),
        (datetime.now(UTC), 0),
        [datetime.now(UTC), 1],
        ("2026-12-23T00:00:00Z", 1),
    ):
        with pytest.raises(ValueError, match="cursor"):
            await service.due_giveaways(after=cursor)
    session.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_giveaway_draw_rejects_corrupt_persisted_entrant_and_winner_state_before_commit():
    session = Mock()
    session.commit = AsyncMock()
    service = CommunityWorkflowService(session)
    malformed = [
        SimpleNamespace(winner_count=True, entrants=[], winners=[], ended_at=None),
        SimpleNamespace(winner_count=2, entrants=[True], winners=[], ended_at=None),
        SimpleNamespace(winner_count=2, entrants=[123], winners=["456"], ended_at=None),
        SimpleNamespace(winner_count=2, entrants="123", winners=[], ended_at=None),
    ]
    for item in malformed:
        with pytest.raises(ValueError):
            await service.draw(item)
    with pytest.raises(ValueError, match="reroll"):
        await service.draw(
            SimpleNamespace(winner_count=1, entrants=[], winners=[], ended_at=None),
            reroll=1,
        )
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_giveaway_creation_for_same_message_returns_one_clean_duplicate_error():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_781
    channel_id = guild_id + 1
    message_id = guild_id + 2
    host_id = guild_id + 3

    async def create(prize: str):
        async with sessions() as session:
            return await CommunityWorkflowService(session).create_giveaway(
                guild_id, channel_id, message_id, host_id,
                prize, 1, timedelta(hours=1),
            )

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))

        outcomes = await asyncio.wait_for(asyncio.gather(
            create("Prize A"), create("Prize B"), return_exceptions=True,
        ), timeout=15)
        assert sum(not isinstance(item, BaseException) for item in outcomes) == 1
        errors = [item for item in outcomes if isinstance(item, BaseException)]
        assert len(errors) == 1
        assert isinstance(errors[0], ValueError)
        assert "already registered" in str(errors[0])

        async with sessions() as session:
            rows = list((await session.scalars(select(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ))).all())
            assert len(rows) == 1
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
        await engine.dispose()


@pytest.mark.asyncio
async def test_giveaway_draw_serializes_with_concurrent_entrant_join():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_791
    channel_id = guild_id + 1
    message_id = guild_id + 2
    host_id = guild_id + 3
    existing_entrant = guild_id + 4
    new_entrant = guild_id + 5

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
            session.add(CommunityGiveaway(
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
                host_id=host_id,
                prize="Concurrency draw",
                winner_count=1,
                ends_at=datetime.now(UTC) - timedelta(seconds=1),
                entrants=[existing_entrant],
                winners=[],
            ))

        async def join() -> bool:
            async with sessions() as session:
                return await CommunityWorkflowService(session).join_giveaway(
                    guild_id, message_id, new_entrant, allow_expired=True,
                )

        async def draw() -> list[int]:
            async with sessions() as session:
                service = CommunityWorkflowService(session)
                item = await service.giveaway(guild_id, (await session.scalar(
                    select(CommunityGiveaway.id).where(
                        CommunityGiveaway.guild_id == guild_id,
                        CommunityGiveaway.message_id == message_id,
                    )
                )))
                assert item is not None
                return await service.draw(item)

        joined, winners = await asyncio.wait_for(asyncio.gather(join(), draw()), timeout=15)

        async with sessions() as session:
            stored = await session.scalar(select(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ))
            assert stored is not None
            assert stored.ended_at is not None
            assert (new_entrant in stored.entrants) is joined
            assert set(winners).issubset(set(stored.entrants))
            assert winners == stored.winners
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_giveaway_draw_calls_share_one_committed_result():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_801
    channel_id = guild_id + 1
    message_id = guild_id + 2
    host_id = guild_id + 3
    entrants = [guild_id + i for i in range(10, 16)]

    async def draw_once() -> list[int]:
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            giveaway_id = await session.scalar(select(CommunityGiveaway.id).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ))
            item = await service.giveaway(guild_id, giveaway_id)
            assert item is not None
            return await service.draw(item)

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
            session.add(CommunityGiveaway(
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
                host_id=host_id,
                prize="Concurrent draw",
                winner_count=2,
                ends_at=datetime.now(UTC) - timedelta(seconds=1),
                entrants=entrants,
                winners=[],
            ))

        first, second = await asyncio.wait_for(asyncio.gather(
            draw_once(), draw_once(),
        ), timeout=15)
        assert first == second
        assert len(first) == 2
        async with sessions() as session:
            stored = await session.scalar(select(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ))
            assert stored is not None
            assert stored.winners == first
            assert stored.ended_at is not None
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
        await engine.dispose()

@pytest.mark.asyncio
async def test_concurrent_giveaway_announcement_claim_is_exclusive_and_recoverable():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_821
    channel_id = guild_id + 1
    message_id = guild_id + 2
    host_id = guild_id + 3
    winner_id = guild_id + 4

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
            session.add(CommunityGiveaway(
                guild_id=guild_id,
                channel_id=channel_id,
                message_id=message_id,
                host_id=host_id,
                prize="Claim lease concurrency",
                winner_count=1,
                ends_at=datetime.now(UTC) - timedelta(minutes=1),
                entrants=[winner_id],
                winners=[winner_id],
                ended_at=datetime.now(UTC) - timedelta(seconds=30),
            ))

        async with sessions() as session:
            giveaway_id = await session.scalar(select(CommunityGiveaway.id).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ))
        assert giveaway_id is not None

        async def claim(token: str):
            async with sessions() as session:
                return await CommunityWorkflowService(session).claim_giveaway_announcement(
                    guild_id, giveaway_id, claim_token=token,
                )

        first, second = await asyncio.wait_for(
            asyncio.gather(claim("worker-a"), claim("worker-b")),
            timeout=15,
        )
        assert sum(item is not None for item in (first, second)) == 1
        stale_token = "worker-b" if first is not None else "worker-a"

        async with sessions() as session:
            due = await CommunityWorkflowService(session).due_giveaways()
            assert due == []

        async with sessions() as session, session.begin():
            await session.execute(update(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ).values(
                announcement_claimed_at=datetime.now(UTC) - timedelta(minutes=20),
            ))

        async with sessions() as session:
            replacement = await CommunityWorkflowService(session).claim_giveaway_announcement(
                guild_id, giveaway_id, claim_token="worker-c",
            )
            assert replacement is not None
            assert replacement.announcement_claim_token == "worker-c"

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            assert await service.renew_giveaway_announcement_claim(
                guild_id, giveaway_id, claim_token="worker-c",
            ) is True
            assert await service.renew_giveaway_announcement_claim(
                guild_id, giveaway_id, claim_token=stale_token,
            ) is False

        async with sessions() as session:
            assert await CommunityWorkflowService(session).release_giveaway_announcement_claim(
                guild_id, giveaway_id, claim_token=stale_token,
            ) is False
            assert await CommunityWorkflowService(session).mark_giveaway_announced(
                guild_id, giveaway_id, expected_winners=[winner_id], claim_token=stale_token,
            ) is False

        async with sessions() as session:
            assert await CommunityWorkflowService(session).mark_giveaway_announced(
                guild_id, giveaway_id, expected_winners=[winner_id], claim_token="worker-c",
            ) is True

        async with sessions() as session:
            stored = await session.scalar(select(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.message_id == message_id,
            ))
            assert stored is not None
            assert stored.announcement_sent_at is not None
            assert stored.announcement_claim_token is None
            assert stored.announcement_claimed_at is None
            assert await CommunityWorkflowService(session).due_giveaways() == []
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
            ))
            await session.execute(delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
            ))
        await engine.dispose()
