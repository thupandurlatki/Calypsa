"""Persistent, privacy-conscious Discord event audit logging."""
from __future__ import annotations

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildAuditSettings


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
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            return
