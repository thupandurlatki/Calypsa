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


def format_ticket_configuration(settings) -> discord.Embed:
    """Render ticket configuration metadata without exposing ticket content."""
    embed = discord.Embed(
        title="Ticket configuration",
        description="Current server ticket routing settings. No ticket records or transcripts are included.",
        color=discord.Color.blurple(),
    )
    if settings is None:
        embed.description = "Tickets are not configured for this server."
        embed.add_field(name="Status", value="Not configured", inline=False)
        embed.set_footer(text="Requires community.manage · Read-only")
        return embed

    def mention_channel(value: object) -> str:
        return f"<#{value}>" if type(value) is int and value > 0 else "Not configured"

    def mention_role(value: object) -> str:
        return f"<@&{value}>" if type(value) is int and value > 0 else "Not configured"

    embed.add_field(name="Status", value="Configured", inline=False)
    embed.add_field(name="Ticket category", value=mention_channel(settings.category_id), inline=True)
    embed.add_field(name="Staff role", value=mention_role(settings.staff_role_id), inline=True)
    embed.add_field(name="Transcript channel", value=mention_channel(settings.transcript_channel_id), inline=True)
    if type(settings.updated_by) is int and settings.updated_by > 0:
        embed.add_field(name="Last updated by", value=f"<@{settings.updated_by}>", inline=True)
    updated_at = getattr(settings, "updated_at", None)
    if updated_at is not None:
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=discord.utils.utcnow().tzinfo)
        embed.add_field(name="Last updated", value=discord.utils.format_dt(updated_at, style="R"), inline=True)
    embed.set_footer(text="Requires community.manage · Read-only")
    return embed
