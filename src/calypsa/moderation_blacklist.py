"""Persistent guild moderation blacklist."""
from __future__ import annotations

from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import AuditLogEntry, ModerationBlacklist


class ModerationBlacklistService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, guild_id: int, user_id: int, reason: str, actor_id: int) -> ModerationBlacklist:
        clean = reason.strip()
        if not clean or len(clean) > 1000:
            raise ValueError("Reason must contain 1–1,000 characters.")
        item = await self.session.scalar(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id))
        if item is None:
            item = ModerationBlacklist(guild_id=guild_id, user_id=user_id, reason=clean, added_by=actor_id)
            self.session.add(item)
        else:
            item.reason, item.added_by = clean, actor_id
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="moderation_blacklist_add", actor_id=actor_id,
            target_id=user_id, details={"reason": clean[:200]}))
        await self.session.commit()
        return item

    async def remove(self, guild_id: int, user_id: int, actor_id: int) -> bool:
        item = await self.session.scalar(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id))
        if item is None:
            return False
        await self.session.delete(item)
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="moderation_blacklist_remove", actor_id=actor_id,
            target_id=user_id, details={}))
        await self.session.commit()
        return True

    async def get(self, guild_id: int, user_id: int) -> ModerationBlacklist | None:
        return await self.session.scalar(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id))

    async def list(self, guild_id: int, limit: int = 25) -> list[ModerationBlacklist]:
        rows = await self.session.scalars(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id).order_by(
            ModerationBlacklist.created_at.desc()).limit(max(1, min(limit, 100))))
        return list(rows.all())
