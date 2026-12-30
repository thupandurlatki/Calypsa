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
