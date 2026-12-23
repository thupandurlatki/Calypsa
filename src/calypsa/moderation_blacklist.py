"""Persistent guild moderation blacklist."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import AuditLogEntry, ModerationBlacklist


class ModerationBlacklistService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _serialize_member_entry(self, guild_id: int, user_id: int) -> None:
        """Serialize add/update/remove for one guild member on PostgreSQL."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:moderation-blacklist:guild:{guild_id}:user:{user_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    @staticmethod
    def _validate_id(value: object, label: str) -> int:
        if type(value) is not int or not 1 <= value <= 9_223_372_036_854_775_807:
            raise ValueError(f"{label} must be a positive PostgreSQL BIGINT.")
        return value

    async def add(self, guild_id: int, user_id: int, reason: str, actor_id: int) -> ModerationBlacklist:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if not isinstance(reason, str):
            raise ValueError("Reason must be a string.")
        clean = reason.strip()
        if not clean or len(clean) > 1000:
            raise ValueError("Reason must contain 1–1,000 characters.")
        await self._serialize_member_entry(guild_id, user_id)
        item = await self.session.scalar(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id
        ).with_for_update())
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
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        await self._serialize_member_entry(guild_id, user_id)
        item = await self.session.scalar(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id
        ).with_for_update())
        if item is None:
            return False
        await self.session.delete(item)
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="moderation_blacklist_remove", actor_id=actor_id,
            target_id=user_id, details={}))
        await self.session.commit()
        return True

    async def get(self, guild_id: int, user_id: int) -> ModerationBlacklist | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        return await self.session.scalar(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id))

    async def list(self, guild_id: int, limit: int = 25) -> list[ModerationBlacklist]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Blacklist page size must be an integer between 1 and 100.")
        rows = await self.session.scalars(select(ModerationBlacklist).where(
            ModerationBlacklist.guild_id == guild_id).order_by(
            ModerationBlacklist.created_at.desc(), ModerationBlacklist.id.desc()).limit(limit))
        return list(rows.all())
