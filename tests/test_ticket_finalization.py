from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import Base
import calypsa.ticket_finalization as finalization_module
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


@pytest.mark.asyncio
async def test_confirmed_finalization_audits_discord_deletion_failure_without_mutating_ticket(monkeypatch):
    guild = SimpleNamespace(id=10, owner_id=99, me=object())
    ticket = SimpleNamespace(id=1, channel_id=100, opener_id=20)

    @asynccontextmanager
    async def fake_session():
        yield object()

    database = SimpleNamespace(session=fake_session)
    bot = SimpleNamespace(_audit_event=AsyncMock())
    view = TicketChannelFinalizationView(
        bot=bot, database=database, guild=guild,
        ticket_id=1, channel_id=100, actor_id=30, opener_id=20,
    )
    view._current_actor_is_authorized = AsyncMock(return_value=True)

    async def fetch_closed_ticket(self, guild_id, ticket_id):
        assert guild_id == 10 and ticket_id == 1
        return ticket

    monkeypatch.setattr(
        CommunityWorkflowService, "ticket_for_finalization", fetch_closed_ticket,
    )
    failure = discord.HTTPException(
        response=SimpleNamespace(status=500, reason="Server Error", headers={}),
        message="Discord rejected deletion",
    )
    channel = SimpleNamespace(
        guild=guild,
        permissions_for=lambda member: SimpleNamespace(manage_channels=True),
        delete=AsyncMock(side_effect=failure),
    )
    monkeypatch.setattr(
        finalization_module, "resolve_closed_ticket_channel",
        AsyncMock(return_value=channel),
    )
    interaction = SimpleNamespace(
        response=SimpleNamespace(
            edit_message=AsyncMock(),
            send_message=AsyncMock(),
        ),
        edit_original_response=AsyncMock(),
    )
    confirm_button = next(
        button for button in view.children if button.label == "Confirm channel deletion"
    )

    await confirm_button.callback(interaction)

    channel.delete.assert_awaited_once()
    assert all(item.disabled for item in view.children)
    actions = [call.args[1] for call in bot._audit_event.await_args_list]
    assert actions == [
        "ticket_channel_delete_retry_requested",
        "ticket_channel_delete_retry_failed",
    ]
    assert "Discord rejected channel deletion" in interaction.edit_original_response.await_args.kwargs["content"]
    assert ticket.channel_id == 100
