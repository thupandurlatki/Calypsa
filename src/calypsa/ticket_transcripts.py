"""Shared formatting for complete Calypsa ticket transcripts."""
from __future__ import annotations

import json
from collections.abc import Iterable

import discord


def build_ticket_transcript(messages: Iterable[discord.Message]) -> str:
    """Serialize message content, attachment metadata and embeds in chronological order."""
    transcript_entries: list[str] = []
    for message in messages:
        entry_lines = [
            f"[{message.created_at.isoformat()}] {message.author} ({message.author.id}): "
            f"{discord.utils.escape_mentions(message.content or '')}"
        ]
        for attachment in getattr(message, "attachments", ()):
            entry_lines.append(
                f"  Attachment: {attachment.filename} ({attachment.size} bytes) — {attachment.url}"
            )
        for embed in getattr(message, "embeds", ()):
            entry_lines.append(
                "  Embed: " + json.dumps(embed.to_dict(), ensure_ascii=False, sort_keys=True)
            )
        transcript_entries.append("\n".join(entry_lines))
    return "\n".join(transcript_entries)
