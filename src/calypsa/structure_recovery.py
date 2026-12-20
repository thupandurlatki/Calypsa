"""Metadata-only snapshots of deleted Discord roles and channels."""
from __future__ import annotations

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildStructureSnapshot


SUPPORTED_CHANNEL_TYPES = frozenset({"text", "voice", "category"})


def serialize_deleted_channel(channel: discord.abc.GuildChannel) -> dict[str, object] | None:
    """Capture restorable channel settings without storing message or member data."""
    channel_type = getattr(getattr(channel, "type", None), "name", "")
    if channel_type not in SUPPORTED_CHANNEL_TYPES:
        return None
    overwrites: list[dict[str, int]] = []
    guild_id = channel.guild.id
    for target, overwrite in getattr(channel, "overwrites", {}).items():
        # Preserve only role-level permission overwrites; member-specific entries
        # are intentionally omitted from recovery snapshots.
        if not isinstance(target, discord.Role) and getattr(target, "id", None) != guild_id:
            continue
        allow, deny = overwrite.pair()
        overwrites.append({
            "role_id": int(target.id),
            "allow": int(allow.value),
            "deny": int(deny.value),
        })
    payload: dict[str, object] = {
        "name": str(channel.name)[:100],
        "type": channel_type,
        "position": max(0, int(getattr(channel, "position", 0))),
        "category_id": getattr(channel, "category_id", None),
        "overwrites": overwrites[:100],
    }
    if channel_type == "text":
        payload.update({
            "nsfw": bool(getattr(channel, "nsfw", False)),
            "slowmode_delay": max(0, min(21600, int(getattr(channel, "slowmode_delay", 0)))),
        })
    elif channel_type == "voice":
        payload.update({
            "bitrate": max(8000, min(384000, int(getattr(channel, "bitrate", 64000)))),
            "user_limit": max(0, min(99, int(getattr(channel, "user_limit", 0)))),
        })
    return payload


def serialize_deleted_role(role: discord.Role) -> dict[str, object] | None:
    """Capture role settings; managed and @everyone roles are not recoverable."""
    if role.is_default() or role.managed:
        return None
    return {
        "name": str(role.name)[:100],
        "permissions": int(role.permissions.value),
        "colour": int(role.colour.value),
        "hoist": bool(role.hoist),
        "mentionable": bool(role.mentionable),
        "position": max(1, int(role.position)),
    }


class StructureSnapshotService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def capture_channel_delete(
        self, channel: discord.abc.GuildChannel, actor_id: int | None = None,
    ) -> GuildStructureSnapshot | None:
        payload = serialize_deleted_channel(channel)
        if payload is None:
            return None
        snapshot = GuildStructureSnapshot(
            guild_id=channel.guild.id, structure_type="channel", structure_id=channel.id,
            actor_id=actor_id, payload=payload, status="available",
        )
        self.session.add(snapshot)
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id, event_type="structure_snapshot_captured",
            actor_id=actor_id, target_id=channel.id, channel_id=channel.id,
            resource_type="discord_channel", resource_id=channel.id,
            details={"snapshot_id": snapshot.id, "structure_type": "channel"},
        ))
        await self.session.commit()
        return snapshot

    async def capture_role_delete(
        self, role: discord.Role, actor_id: int | None = None,
    ) -> GuildStructureSnapshot | None:
        payload = serialize_deleted_role(role)
        if payload is None:
            return None
        snapshot = GuildStructureSnapshot(
            guild_id=role.guild.id, structure_type="role", structure_id=role.id,
            actor_id=actor_id, payload=payload, status="available",
        )
        self.session.add(snapshot)
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=role.guild.id, event_type="structure_snapshot_captured",
            actor_id=actor_id, target_id=role.id,
            resource_type="discord_role", resource_id=role.id,
            details={"snapshot_id": snapshot.id, "structure_type": "role"},
        ))
        await self.session.commit()
        return snapshot

    async def recent(self, guild_id: int, limit: int = 10) -> list[GuildStructureSnapshot]:
        if not 1 <= limit <= 25:
            raise ValueError("Structure snapshot limit must be between 1 and 25.")
        result = await self.session.scalars(
            select(GuildStructureSnapshot).where(
                GuildStructureSnapshot.guild_id == guild_id,
                GuildStructureSnapshot.status == "available",
            ).order_by(GuildStructureSnapshot.created_at.desc(), GuildStructureSnapshot.id.desc())
            .limit(limit)
        )
        return list(result.all())
