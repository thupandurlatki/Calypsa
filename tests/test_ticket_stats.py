from __future__ import annotations

import pytest

from calypsa.ticket_stats import format_ticket_configuration, format_ticket_operations_summary


def test_ticket_operations_summary_formats_aggregate_counts_without_private_content():
    embed = format_ticket_operations_summary({
        "open_tickets": 3,
        "closed_tickets": 7,
        "other_tickets": 1,
        "active_panels": 2,
        "inactive_panels": 1,
    })
    fields = {field.name: field.value for field in embed.fields}
    assert embed.title == "Ticket operations summary"
    assert fields == {
        "Open tickets": "3",
        "Closed tickets": "7",
        "Other ticket statuses": "1",
        "Total tickets": "11",
        "Active panels": "2",
        "Inactive panels": "1",
        "Total panels": "3",
    }
    assert "transcripts are not included" in embed.description
    assert "community.manage" in embed.footer.text.lower()


@pytest.mark.parametrize(
    "summary",
    [
        None,
        [],
        {},
        {"open_tickets": True, "closed_tickets": 0, "other_tickets": 0, "active_panels": 0, "inactive_panels": 0},
        {"open_tickets": -1, "closed_tickets": 0, "other_tickets": 0, "active_panels": 0, "inactive_panels": 0},
        {"open_tickets": 0, "closed_tickets": 0, "other_tickets": 0, "active_panels": 0, "inactive_panels": 0.5},
    ],
)
def test_ticket_operations_summary_rejects_invalid_counts(summary):
    with pytest.raises(ValueError):
        format_ticket_operations_summary(summary)


def test_ticket_configuration_formatter_reports_unconfigured_state():
    embed = format_ticket_configuration(None)
    assert embed.title == "Ticket configuration"
    assert embed.fields[0].name == "Status"
    assert embed.fields[0].value == "Not configured"
    assert "ticket records" not in (embed.description or "").lower()


def test_ticket_configuration_formatter_renders_safe_metadata():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    settings = SimpleNamespace(
        category_id=100,
        staff_role_id=200,
        transcript_channel_id=300,
        updated_by=400,
        updated_at=datetime(2026, 12, 31, tzinfo=UTC),
    )
    embed = format_ticket_configuration(settings)
    fields = {field.name: field.value for field in embed.fields}
    assert fields["Status"] == "Configured"
    assert fields["Ticket category"] == "<#100>"
    assert fields["Staff role"] == "<@&200>"
    assert fields["Transcript channel"] == "<#300>"
    assert fields["Last updated by"] == "<@400>"
    assert "Last updated" in fields
    assert "transcript content" not in (embed.description or "").lower()
