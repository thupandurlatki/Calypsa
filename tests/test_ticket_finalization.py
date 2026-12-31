from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import Base
from calypsa.ticket_finalization import TicketChannelFinalizationView, resolve_closed_ticket_channel


@pytest.mark.asyncio
async def test_ticket_finalization_lookup_is_guild_scoped_closed_only_and_never_loads_transcript():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            ticket = await service.create_ticket(10, 100, 20)
            assert await service.ticket_for_finalization(10, ticket.id) is None
            current = await service.ticket(ticket.channel_id)
            assert current is not None
            assert await service.close_ticket(current, 21, "PRIVATE TRANSCRIPT")
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            result = await service.ticket_for_finalization(10, ticket.id)
            assert result is not None
            assert result.channel_id == 100
            assert "transcript" in sa_inspect(result).unloaded
            assert await service.ticket_for_finalization(11, ticket.id) is None
            with pytest.raises(ValueError):
                await service.ticket_for_finalization(10, 0)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_finalization_confirmation_is_bound_to_requesting_actor_and_server():
    guild = SimpleNamespace(id=10)
    view = TicketChannelFinalizationView(
        bot=SimpleNamespace(), database=SimpleNamespace(), guild=guild,
        ticket_id=1, channel_id=100, actor_id=20, opener_id=21,
    )
    assert {button.label for button in view.children} == {
        "Confirm channel deletion", "Cancel",
    }
    response = SimpleNamespace(send_message=AsyncMock())
    other_actor = SimpleNamespace(
        user=SimpleNamespace(id=22), guild=SimpleNamespace(id=10), response=response,
    )
    assert await view.interaction_check(other_actor) is False
    response.send_message.assert_awaited_once()
    response.send_message.reset_mock()

    wrong_guild = SimpleNamespace(
        user=SimpleNamespace(id=20), guild=SimpleNamespace(id=11), response=response,
    )
    assert await view.interaction_check(wrong_guild) is False
    response.send_message.assert_awaited_once()

    valid = SimpleNamespace(
        user=SimpleNamespace(id=20), guild=SimpleNamespace(id=10), response=response,
    )
    assert await view.interaction_check(valid) is True
    dm_confirmation = SimpleNamespace(
        user=SimpleNamespace(id=20), guild=None, response=response,
    )
    assert await view.interaction_check(dm_confirmation) is True


@pytest.mark.asyncio
async def test_closed_ticket_channel_resolver_rejects_non_text_channels():
    guild = SimpleNamespace(id=10, get_channel=lambda channel_id: SimpleNamespace(guild=SimpleNamespace(id=10)))
    assert await resolve_closed_ticket_channel(guild, 100) is None
