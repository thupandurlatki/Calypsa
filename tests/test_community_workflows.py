from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import Base, CommunityTicket


@pytest.mark.asyncio
async def test_only_one_open_ticket_per_guild_member_and_reopen_after_close():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with sessions() as session:
            first = await CommunityWorkflowService(session).create_ticket(
                guild_id=10, channel_id=100, opener_id=20,
            )

        with pytest.raises(IntegrityError):
            async with sessions() as session:
                await CommunityWorkflowService(session).create_ticket(
                    guild_id=10, channel_id=101, opener_id=20,
                )

        async with sessions() as session:
            current = await CommunityWorkflowService(session).ticket(first.channel_id)
            assert current is not None
            await CommunityWorkflowService(session).close_ticket(
                current, actor_id=20, transcript="Ticket transcript",
            )

        async with sessions() as session:
            reopened = await CommunityWorkflowService(session).create_ticket(
                guild_id=10, channel_id=102, opener_id=20,
            )
            assert reopened.status == "open"

        async with sessions() as session:
            other_guild = await CommunityWorkflowService(session).create_ticket(
                guild_id=11, channel_id=103, opener_id=20,
            )
            other_member = await CommunityWorkflowService(session).create_ticket(
                guild_id=10, channel_id=104, opener_id=21,
            )
            assert other_guild.guild_id == 11
            assert other_member.opener_id == 21
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_close_is_serialized_and_cannot_overwrite_first_transcript():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with sessions() as session:
            item = await CommunityWorkflowService(session).create_ticket(
                guild_id=30, channel_id=300, opener_id=40,
            )

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            current = await service.ticket(item.channel_id)
            assert current is not None
            assert await service.close_ticket(current, actor_id=40, transcript="first") is True

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            assert await service.close_ticket(item, actor_id=50, transcript="stale second") is False

        async with sessions() as session:
            stored = await session.get(CommunityTicket, item.id)
            assert stored is not None
            assert stored.status == "closed"
            assert stored.closed_by == 40
            assert stored.transcript == "first"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_close_persists_transcript_longer_than_previous_column_limit():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    transcript = "complete transcript line\n" * 3000
    try:
        async with sessions() as session:
            item = await CommunityWorkflowService(session).create_ticket(
                guild_id=70, channel_id=700, opener_id=80,
            )
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            current = await service.ticket(700)
            assert current is not None
            assert await service.close_ticket(current, actor_id=80, transcript=transcript) is True
        async with sessions() as session:
            stored = await session.get(CommunityTicket, item.id)
            assert stored is not None
            assert stored.transcript == transcript
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_close_persists_transcript_larger_than_former_service_cap():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    transcript = "large embed metadata " * 30000

    try:
        async with sessions() as session:
            item = await CommunityWorkflowService(session).create_ticket(
                guild_id=90, channel_id=900, opener_id=91,
            )
        async with sessions() as session:
            current = await CommunityWorkflowService(session).ticket(item.channel_id)
            assert current is not None
            assert await CommunityWorkflowService(session).close_ticket(
                current, actor_id=91, transcript=transcript,
            )
        async with sessions() as session:
            stored = await session.get(CommunityTicket, item.id)
            assert stored is not None
            assert stored.transcript == transcript
            assert len(stored.transcript) > 400000
    finally:
        await engine.dispose()



def test_giveaway_due_index_covers_keyset_ordering():
    from calypsa.models import CommunityGiveaway

    index = next(
        item for item in CommunityGiveaway.__table__.indexes
        if item.name == "ix_community_giveaways_announcement_due"
    )
    assert list(index.columns.keys()) == ["announcement_sent_at", "ends_at", "id"]
