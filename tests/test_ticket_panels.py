from __future__ import annotations

import discord
import pytest

from calypsa.ticket_panels import (
    CUSTOM_ID_PREFIX,
    build_ticket_panel_embed,
    build_ticket_panel_view,
    parse_ticket_panel_custom_id,
)


def test_ticket_panel_custom_id_parser_rejects_malformed_and_unrelated_ids():
    assert parse_ticket_panel_custom_id("other:button") is None
    assert parse_ticket_panel_custom_id(f"{CUSTOM_ID_PREFIX}17") == 17
    for value in (
        f"{CUSTOM_ID_PREFIX}", f"{CUSTOM_ID_PREFIX}0", f"{CUSTOM_ID_PREFIX}-1",
        f"{CUSTOM_ID_PREFIX}1.5", f"{CUSTOM_ID_PREFIX}１２",
        f"{CUSTOM_ID_PREFIX}2147483648",
    ):
        assert parse_ticket_panel_custom_id(value) == 0


def test_ticket_panel_view_uses_persistent_database_bound_component_id():
    view = build_ticket_panel_view(42)
    assert view.timeout is None
    assert len(view.children) == 1
    button = view.children[0]
    assert isinstance(button, discord.ui.Button)
    assert button.custom_id == f"{CUSTOM_ID_PREFIX}42"
    assert button.label == "Open a ticket"
    disabled_view = build_ticket_panel_view(42, disabled=True)
    assert disabled_view.children[0].disabled is True
    with pytest.raises(ValueError):
        build_ticket_panel_view(True)
    with pytest.raises(ValueError):
        build_ticket_panel_view(0)


def test_ticket_panel_embed_describes_private_visibility():
    embed = build_ticket_panel_embed()
    assert embed.title == "Need help? Open a support ticket"
    assert "private support channel" in embed.description
    assert "configured support staff" in embed.description


@pytest.mark.asyncio
async def test_ticket_persistence_verifier_distinguishes_absent_and_committed_channels():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.models import Base
    from calypsa.ticket_panels import _verify_ticket_persistence

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    class Database:
        def session(self):
            return sessions()

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        database = Database()
        verified, item = await _verify_ticket_persistence(database, 900)
        assert verified is True and item is None
        async with sessions() as session:
            await CommunityWorkflowService(session).create_ticket(1, 900, 901)
        verified, item = await _verify_ticket_persistence(database, 900)
        assert verified is True and item is not None
        assert item.guild_id == 1 and item.opener_id == 901
    finally:
        await engine.dispose()


def test_ticket_panel_model_uses_the_same_named_unique_constraint_as_migration():
    from calypsa.models import CommunityTicketPanel

    constraints = {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in CommunityTicketPanel.__table__.constraints
        if constraint.name
    }
    assert constraints["uq_community_ticket_panels_message_id"] == ("message_id",)


def test_ticket_panel_inventory_displays_only_panel_metadata():
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from calypsa.ticket_panels import format_ticket_panel_inventory

    panels = [
        SimpleNamespace(id=7, channel_id=123456789012345678, is_active=True, created_at=datetime(2026, 12, 30, tzinfo=UTC)),
        SimpleNamespace(id=6, channel_id=223456789012345678, is_active=False, created_at=datetime(2026, 12, 29, tzinfo=UTC)),
    ]
    rendered = format_ticket_panel_inventory(panels)
    assert "#7" in rendered and "<#123456789012345678>" in rendered and "Active" in rendered
    assert "#6" in rendered and "<#223456789012345678>" in rendered and "Inactive" in rendered
    assert "transcript" not in rendered.lower()
    assert format_ticket_panel_inventory([], page=1) == "No ticket panels are registered in this server."
    page_two = format_ticket_panel_inventory(panels, page=2, limit=2, has_more=True)
    assert "**Ticket panels · Page 2**" in page_two
    assert "Previous: `;ticket panels 2 1`" in page_two
    assert "Next: `;ticket panels 2 3`" in page_two
    empty_page = format_ticket_panel_inventory([], page=2)
    assert "No ticket panels are registered on page 2 in this server." in empty_page
    assert "Previous: `;ticket panels 10 1`" in empty_page
    capped = format_ticket_panel_inventory(panels, page=1000, limit=25, has_more=True)
    assert "maximum page (1,000) has been reached" in capped
    active_page = format_ticket_panel_inventory(panels[:1], page=2, limit=1, has_more=True, status="active")
    assert "**Active ticket panels · Page 2**" in active_page
    assert "Next: `;ticket panels 1 3 active`" in active_page
    assert "/ticket panels limit:1 page:3 status:active" in active_page
    inactive_empty = format_ticket_panel_inventory([], page=2, limit=5, status="inactive")
    assert "No inactive ticket panels are registered on page 2" in inactive_empty
    assert "Previous: `;ticket panels 5 1 inactive`" in inactive_empty
    assert "/ticket panels limit:5 page:1 status:inactive" in inactive_empty
    with pytest.raises(ValueError):
        format_ticket_panel_inventory([], status=None)
    inconsistent_empty = format_ticket_panel_inventory([], page=2, limit=10, has_more=True)
    assert "Previous: `;ticket panels 10 1`" in inconsistent_empty
    assert "Next:" not in inconsistent_empty
