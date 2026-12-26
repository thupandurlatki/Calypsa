from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from calypsa.community_greetings import render_greeting_template


def test_greeting_template_expands_member_and_server_placeholders_without_evaluation():
    guild = SimpleNamespace(id=123, name="Calypsa Community", member_count=42)
    member = SimpleNamespace(
        id=456, name="Kiet", display_name="Kiet Display", mention="<@456>",
        guild=guild, created_at=datetime(2024, 5, 6, tzinfo=timezone.utc),
    )
    result = render_greeting_template(
        "Welcome {mention} ({user}/{username}) to {server}; {member_count} members; {account_created}; {unknown}.",
        member,
    )
    assert result == "Welcome <@456> (Kiet Display/Kiet) to Calypsa Community; 42 members; 2024-05-06; {unknown}."


def test_greeting_template_can_suppress_member_mentions_for_leave_events():
    guild = SimpleNamespace(id=123, name="Calypsa Community", member_count=41)
    member = SimpleNamespace(
        id=456, name="Kiet", display_name="Kiet Display", mention="<@456>",
        guild=guild, created_at=datetime(2024, 5, 6, tzinfo=timezone.utc),
    )
    assert render_greeting_template("{user} ({mention}) left {server}.", member, allow_member_mention=False) == "Kiet Display () left Calypsa Community."



def test_greeting_placeholder_values_are_not_reinterpreted_as_templates():
    guild = SimpleNamespace(id=123, name="Real Server", member_count=42)
    member = SimpleNamespace(
        id=456, name="{server}", display_name="{server}", mention="<@456>",
        guild=guild, created_at=datetime(2024, 5, 6, tzinfo=timezone.utc),
    )
    assert render_greeting_template("{user} / {username}", member) == "{server} / {server}"
