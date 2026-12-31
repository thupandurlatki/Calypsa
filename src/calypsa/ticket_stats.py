"""Compact, privacy-preserving staff ticket operations summary."""
from __future__ import annotations

import discord


def format_ticket_operations_summary(summary: dict[str, int]) -> discord.Embed:
    """Render aggregate ticket and panel counts without exposing per-ticket data."""
    keys = ("open_tickets", "closed_tickets", "other_tickets", "active_panels", "inactive_panels")
    if not isinstance(summary, dict) or any(
        type(summary.get(key)) is not int or summary[key] < 0 for key in keys
    ):
        raise ValueError("Ticket operations summary must contain non-negative integer counts.")

    open_tickets = summary["open_tickets"]
    closed_tickets = summary["closed_tickets"]
    other_tickets = summary["other_tickets"]
    active_panels = summary["active_panels"]
    inactive_panels = summary["inactive_panels"]
    embed = discord.Embed(
        title="Ticket operations summary",
        description="Guild-scoped aggregate counts. Individual tickets and transcripts are not included.",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Open tickets", value=str(open_tickets), inline=True)
    embed.add_field(name="Closed tickets", value=str(closed_tickets), inline=True)
    embed.add_field(name="Other ticket statuses", value=str(other_tickets), inline=True)
    embed.add_field(name="Total tickets", value=str(open_tickets + closed_tickets + other_tickets), inline=True)
    embed.add_field(name="Active panels", value=str(active_panels), inline=True)
    embed.add_field(name="Inactive panels", value=str(inactive_panels), inline=True)
    embed.add_field(name="Total panels", value=str(active_panels + inactive_panels), inline=True)
    embed.set_footer(text="Requires community.manage · Read-only")
    return embed
