"""Persistent, privacy-conscious Discord event audit logging."""
from __future__ import annotations

import asyncio
import logging
import time

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildAuditSettings

log = logging.getLogger(__name__)


class AuditNotificationDispatcher:
    """Bounded, serialized audit-message delivery outside event handlers."""

    def __init__(self, *, max_queue_size: int = 500, min_interval: float = 1.0) -> None:
        self._queue: asyncio.Queue[tuple[discord.TextChannel, discord.Embed]] = asyncio.Queue(
            maxsize=max(1, int(max_queue_size))
        )
        self.min_interval = max(0.0, float(min_interval))
        self.dropped = 0
        self.delivered = 0
        self.failed = 0
        self._enqueued_at: asyncio.Queue[float] = asyncio.Queue(maxsize=max(1, int(max_queue_size)))

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    @property
    def oldest_pending_age_seconds(self) -> int:
        """Return the age of the oldest queued notification, or zero when empty."""
        try:
            oldest = self._enqueued_at._queue[0]
        except IndexError:
            return 0
        return max(0, int(time.monotonic() - oldest))

    def enqueue(self, channel: discord.TextChannel, embed: discord.Embed) -> bool:
        try:
            self._queue.put_nowait((channel, embed))
            self._enqueued_at.put_nowait(time.monotonic())
            return True
        except asyncio.QueueFull:
            self.dropped += 1
            log.warning(
                "Audit notification queue is full; notification was dropped (total dropped: %d).",
                self.dropped,
            )
            return False

    async def drain(self, timeout: float = 5.0) -> None:
        """Wait briefly for pending notifications to finish during shutdown."""
        await asyncio.wait_for(self._queue.join(), timeout=max(0.0, float(timeout)))

    async def run(self) -> None:
        while True:
            channel, embed = await self._queue.get()
            try:
                self._enqueued_at.get_nowait()
                self._enqueued_at.task_done()
            except asyncio.QueueEmpty:
                pass
            try:
                await channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                self.delivered += 1
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                self.failed += 1
                log.warning("Audit notification delivery failed for channel %s.", channel.id)
            except Exception:
                self.failed += 1
                log.exception("Unexpected audit notification delivery failure for channel %s.", channel.id)
            finally:
                self._queue.task_done()
            if self.min_interval:
                await asyncio.sleep(self.min_interval)


class AuditLogService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self, guild_id: int, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        details: dict[str, object] | None = None,
    ) -> AuditLogEntry:
        if not event_type or len(event_type) > 50:
            raise ValueError("Audit event type must contain 1–50 characters.")
        entry = AuditLogEntry(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=target_id, channel_id=channel_id, details=details or {},
        )
        self.session.add(entry)
        await self.session.commit()
        return entry

    async def set_log_channel(self, guild_id: int, channel_id: int, actor_id: int) -> GuildAuditSettings:
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, log_channel_id=channel_id, enabled=True, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.log_channel_id = channel_id
            settings.enabled = True
            settings.updated_by = actor_id
        await self.session.commit()
        return settings

    async def disable_notifications(self, guild_id: int, actor_id: int) -> None:
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, enabled=False, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.enabled = False
            settings.updated_by = actor_id
        await self.session.commit()

    async def get_settings(self, guild_id: int) -> GuildAuditSettings | None:
        return await self.session.get(GuildAuditSettings, guild_id)

    async def recent(self, guild_id: int, limit: int = 15) -> list[AuditLogEntry]:
        if not 1 <= limit <= 50:
            raise ValueError("Audit history limit must be between 1 and 50.")
        result = await self.session.scalars(
            select(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id)
            .order_by(AuditLogEntry.created_at.desc(), AuditLogEntry.id.desc()).limit(limit)
        )
        return list(result.all())

    async def emit(
        self, guild: discord.Guild, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        details: dict[str, object] | None = None,
        notification_dispatcher: AuditNotificationDispatcher | None = None,
    ) -> None:
        await self.record(
            guild.id, event_type, actor_id=actor_id, target_id=target_id,
            channel_id=channel_id, details=details,
        )
        settings = await self.get_settings(guild.id)
        if settings is None or not settings.enabled or settings.log_channel_id is None:
            return
        channel = guild.get_channel(settings.log_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        description = "\n".join(
            "**" + key.replace("_", " ").title() + ":** " + str(value)
            for key, value in (details or {}).items()
        )[:4000] or "No additional metadata."
        embed = discord.Embed(title=event_type.replace("_", " ").title(), description=description, color=discord.Color.blurple())
        if actor_id is not None:
            embed.add_field(name="Actor", value=f"<@{actor_id}> ({actor_id})", inline=True)
        if target_id is not None:
            embed.add_field(name="Target", value=f"<@{target_id}> ({target_id})", inline=True)
        if channel_id is not None:
            embed.add_field(name="Channel", value=f"<#{channel_id}>", inline=True)
        if notification_dispatcher is not None:
            notification_dispatcher.enqueue(channel, embed)
            return
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            return
