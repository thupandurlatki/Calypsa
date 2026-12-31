"""Privacy-preserving staff inventory rendering for closed tickets."""
from __future__ import annotations

from datetime import UTC

import discord


def format_closed_ticket_inventory(
    tickets, *, page: int = 1, limit: int = 10, has_more: bool = False,
    member: discord.Member | None = None,
) -> discord.Embed:
    """Render closed-ticket metadata only; never include stored transcript content."""
    if type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError("Ticket history limit must be an integer between 1 and 25.")
    if type(page) is not int or not 1 <= page <= 1000:
        raise ValueError("Ticket history page must be an integer between 1 and 1000.")
    if type(has_more) is not bool:
        raise ValueError("Ticket history continuation flag must be a boolean.")
    member_label = (
        f" for **{discord.utils.escape_markdown(member.display_name)}** (`{member.id}`)"
        if member is not None else ""
    )
    embed = discord.Embed(title="Closed ticket history", color=discord.Color.blurple())
    if not tickets:
        embed.description = (
            f"There are no closed tickets{member_label} in this server."
            if page == 1 else f"No closed tickets{member_label} were found on page {page}."
        )
    else:
        embed.description = (
            f"Showing {len(tickets)} closed ticket(s){member_label}."
            if page == 1 else f"Showing {len(tickets)} closed ticket(s){member_label} · Page {page}."
        )

    prefix_member_arg = f" {member.mention}" if member is not None else ""
    slash_member_arg = f" member:{member.mention}" if member is not None else ""
    navigation = []
    if page > 1:
        navigation.append(
            f"Previous: `;ticket history {limit} {page - 1}{prefix_member_arg}` / "
            f"`/ticket history limit:{limit} page:{page - 1}{slash_member_arg}`"
        )
    if has_more and tickets and page < 1000:
        navigation.append(
            f"Next: `;ticket history {limit} {page + 1}{prefix_member_arg}` / "
            f"`/ticket history limit:{limit} page:{page + 1}{slash_member_arg}`"
        )
    elif has_more and tickets:
        navigation.append("More closed tickets exist, but the maximum page (1,000) has been reached.")
    if navigation:
        embed.description = (embed.description or "") + "\n" + " · ".join(navigation)

    for item in tickets:
        closed_at = item.closed_at
        if closed_at is None:
            closed_label = "closure time unavailable"
        else:
            if closed_at.tzinfo is None:
                closed_at = closed_at.replace(tzinfo=UTC)
            else:
                closed_at = closed_at.astimezone(UTC)
            closed_label = discord.utils.format_dt(closed_at, style="R")
        closer = f"<@{item.closed_by}>" if item.closed_by is not None else "Unknown"
        embed.add_field(
            name=f"Ticket #{item.id}",
            value=f"<#{item.channel_id}> · Opened by <@{item.opener_id}> · Closed by {closer} · {closed_label}",
            inline=False,
        )
    return embed
