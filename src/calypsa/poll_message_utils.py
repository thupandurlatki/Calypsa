"""Best-effort Discord message compensation for poll persistence failures."""
from __future__ import annotations

import logging

import discord

log = logging.getLogger(__name__)


async def mark_unconfirmed_poll_message(
    message: discord.Message,
    embed: discord.Embed,
    *,
    channel_id: int,
) -> None:
    """Stop an unpersisted/ambiguous poll message from collecting votes without deleting it."""
    failed_embed = discord.Embed.from_dict(embed.to_dict())
    failed_embed.set_footer(text="Creation status unknown · Please disregard until verified")
    # Stop new votes first; even if the footer edit fails, this uncertain message
    # must not keep accumulating reactions that look like recorded poll results.
    try:
        await message.clear_reactions()
    except Exception:
        log.warning(
            "Unconfirmed poll message in channel %s could not have reactions cleared.",
            channel_id,
        )
    try:
        await message.edit(embed=failed_embed, allowed_mentions=discord.AllowedMentions.none())
    except Exception:
        log.warning("Unconfirmed poll message in channel %s could not be marked.", channel_id)



def build_closed_poll_embeds(
    message: discord.Message,
    poll,
    *,
    resolver_label: str,
) -> list[discord.Embed] | None:
    """Return copied embeds with durable poll totals, preserving all other embed content."""
    labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    if not message.embeds or poll.final_results is None:
        return None
    if not 2 <= len(poll.options) <= len(labels) or len(poll.options) != len(poll.final_results):
        log.warning("Poll #%s has invalid frozen result metadata.", poll.id)
        return None
    embeds = [discord.Embed.from_dict(existing.to_dict()) for existing in message.embeds]
    embeds[0].description = "\n".join(
        f"{labels[index]} {discord.utils.escape_markdown(option)} — "
        f"{poll.final_results[index]} vote(s)"
        for index, option in enumerate(poll.options)
    )
    embeds[0].set_footer(text=f"Poll #{poll.id} · Closed by {resolver_label}")
    return embeds
