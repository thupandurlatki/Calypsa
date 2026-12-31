from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from calypsa.ticket_history import format_closed_ticket_inventory


def test_closed_ticket_inventory_renders_metadata_without_transcript_content():
    ticket = SimpleNamespace(
        id=7,
        channel_id=700,
        opener_id=70,
        closed_by=71,
        closed_at=datetime(2026, 12, 31, tzinfo=UTC),
        transcript="PRIVATE TRANSCRIPT MUST NEVER APPEAR",
    )
    member = SimpleNamespace(id=70, display_name="Ticket Opener", mention="<@70>")
    embed = format_closed_ticket_inventory(
        [ticket], page=2, limit=5, has_more=True, member=member,
    )
    rendered = " ".join([
        embed.title or "", embed.description or "",
        *(field.name + " " + field.value for field in embed.fields),
    ])
    assert embed.title == "Closed ticket history"
    assert "Ticket #7" in rendered
    assert "<#700>" in rendered
    assert "<@70>" in rendered and "<@71>" in rendered
    assert ";ticket history 5 1 <@70>" in rendered
    assert "/ticket history limit:5 page:1 member:<@70>" in rendered
    assert "PRIVATE TRANSCRIPT" not in rendered


def test_closed_ticket_inventory_handles_empty_and_maximum_page_without_false_next_link():
    empty = format_closed_ticket_inventory([], page=2, limit=10, has_more=True)
    assert "No closed tickets" in (empty.description or "")
    assert "Next:" not in (empty.description or "")
    final = format_closed_ticket_inventory(
        [SimpleNamespace(
            id=1, channel_id=10, opener_id=20, closed_by=None, closed_at=None,
            transcript="PRIVATE",
        )],
        page=1000, limit=25, has_more=True,
    )
    assert "maximum page (1,000)" in (final.description or "")
    assert "closure time unavailable" in final.fields[0].value
    assert "Closed by Unknown" in final.fields[0].value
    assert "PRIVATE" not in final.fields[0].value


@pytest.mark.parametrize(
    ("limit", "page", "has_more"),
    [(0, 1, False), (26, 1, False), (10, 0, False), (10, 1001, False),
     (True, 1, False), (10, True, False), (10, 1, 1)],
)
def test_closed_ticket_inventory_rejects_invalid_pagination(limit, page, has_more):
    with pytest.raises(ValueError):
        format_closed_ticket_inventory([], limit=limit, page=page, has_more=has_more)
