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
    with pytest.raises(ValueError):
        build_ticket_panel_view(True)
    with pytest.raises(ValueError):
        build_ticket_panel_view(0)


def test_ticket_panel_embed_describes_private_visibility():
    embed = build_ticket_panel_embed()
    assert embed.title == "Need help? Open a support ticket"
    assert "private support channel" in embed.description
    assert "configured support staff" in embed.description
