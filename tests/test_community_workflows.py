from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import Base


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
