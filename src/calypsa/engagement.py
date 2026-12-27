"""Community engagement services inspired by mature Discord management bots.

This module intentionally keeps the feature set conservative: welcome/leave/boost
messages, durable invite attribution, channel counters, and safe autoresponders.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import (
    GuildCounter,
    GuildCustomCommand,
    GuildInviteTrackingSettings,
    GuildWelcomeSettings,
    InviteJoinEvent,
    TrackedInvite,
)

MAX_BIGINT = 9_223_372_036_854_775_807
ALLOWED_COUNTER_METRICS = {"members", "humans", "bots", "boosts", "channels", "roles", "online"}


class EngagementError(ValueError):
    """Invalid engagement configuration or operation."""


class EngagementService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _id(value: object, label: str) -> int:
        if type(value) is not int or not 1 <= value <= MAX_BIGINT:
            raise EngagementError(f"{label} must be a positive PostgreSQL BIGINT.")
        return value

    @staticmethod
    def _optional_id(value: object, label: str) -> int | None:
        if value is None:
            return None
        return EngagementService._id(value, label)

    @staticmethod
    def _text(value: object, label: str, maximum: int) -> str:
        if not isinstance(value, str):
            raise EngagementError(f"{label} must be text.")
        value = value.strip()
        if not value or len(value) > maximum:
            raise EngagementError(f"{label} must contain 1–{maximum} characters.")
        return value

    async def get_welcome(self, guild_id: int) -> GuildWelcomeSettings | None:
        self._id(guild_id, "Guild ID")
        return await self.session.get(GuildWelcomeSettings, guild_id)

    async def configure_welcome(self, guild_id: int, actor_id: int, *, enabled: bool,
                                join_channel_id: int | None, join_message: str | None,
                                leave_channel_id: int | None, leave_message: str | None,
                                boost_channel_id: int | None, boost_message: str | None) -> GuildWelcomeSettings:
        guild_id = self._id(guild_id, "Guild ID")
        actor_id = self._id(actor_id, "Actor ID")
        if type(enabled) is not bool:
            raise EngagementError("Welcome enabled must be a boolean.")
        clean_join = None if join_message is None else self._text(join_message, "Join message", 1000)
        clean_leave = None if leave_message is None else self._text(leave_message, "Leave message", 1000)
        clean_boost = None if boost_message is None else self._text(boost_message, "Boost message", 1000)
        item = await self.session.get(GuildWelcomeSettings, guild_id)
        if item is None:
            item = GuildWelcomeSettings(guild_id=guild_id)
            self.session.add(item)
        item.enabled = enabled
        item.join_channel_id = self._optional_id(join_channel_id, "Join channel")
        item.join_message = clean_join
        item.leave_channel_id = self._optional_id(leave_channel_id, "Leave channel")
        item.leave_message = clean_leave
        item.boost_channel_id = self._optional_id(boost_channel_id, "Boost channel")
        item.boost_message = clean_boost
        item.updated_by = actor_id
        await self.session.commit()
        await self.session.refresh(item)
        return item

    @staticmethod
    def render_message(template: str, *, user_mention: str, user_id: int, guild_name: str,
                       member_count: int, channel_name: str | None = None) -> str:
        values = {
            "{user}": user_mention,
            "{user_id}": str(user_id),
            "{guild}": guild_name,
            "{member_count}": str(member_count),
            "{channel}": channel_name or "",
        }
        rendered = template
        for key, value in values.items():
            rendered = rendered.replace(key, value)
        return rendered[:2000]

    async def get_invite_settings(self, guild_id: int) -> GuildInviteTrackingSettings | None:
        self._id(guild_id, "Guild ID")
        return await self.session.get(GuildInviteTrackingSettings, guild_id)

    async def configure_invite_tracking(self, guild_id: int, actor_id: int, *, enabled: bool,
                                        fake_delay_days: int, count_rejoins: bool) -> GuildInviteTrackingSettings:
        guild_id = self._id(guild_id, "Guild ID")
        actor_id = self._id(actor_id, "Actor ID")
        if type(enabled) is not bool or type(count_rejoins) is not bool:
            raise EngagementError("Invite tracking boolean settings are invalid.")
        if type(fake_delay_days) is not int or not 0 <= fake_delay_days <= 3650:
            raise EngagementError("Fake delay must be between 0 and 3650 days.")
        item = await self.session.get(GuildInviteTrackingSettings, guild_id)
        if item is None:
            item = GuildInviteTrackingSettings(guild_id=guild_id)
            self.session.add(item)
        item.enabled = enabled
        item.fake_delay_days = fake_delay_days
        item.count_rejoins = count_rejoins
        item.updated_by = actor_id
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def upsert_invite_snapshot(self, guild_id: int, invite: dict[str, Any]) -> None:
        guild_id = self._id(guild_id, "Guild ID")
        code = self._text(invite.get("code"), "Invite code", 64)
        item = await self.session.scalar(select(TrackedInvite).where(
            TrackedInvite.guild_id == guild_id, TrackedInvite.code == code))
        inviter_id = self._optional_id(invite.get("inviter_id"), "Invite inviter")
        channel_id = self._optional_id(invite.get("channel_id"), "Invite channel")
        values = {
            "inviter_id": inviter_id, "channel_id": channel_id,
            "uses": max(0, int(invite.get("uses") or 0)),
            "max_uses": int(invite["max_uses"]) if invite.get("max_uses") is not None else None,
            "max_age": max(0, int(invite.get("max_age") or 0)),
            "temporary": bool(invite.get("temporary", False)),
            "deleted_at": None, "last_seen_at": datetime.now(UTC),
        }
        if item is None:
            self.session.add(TrackedInvite(guild_id=guild_id, code=code, **values))
        else:
            for key, value in values.items():
                setattr(item, key, value)
        await self.session.commit()

    async def mark_invite_deleted(self, guild_id: int, code: str) -> None:
        guild_id = self._id(guild_id, "Guild ID")
        code = self._text(code, "Invite code", 64)
        await self.session.execute(update(TrackedInvite).where(
            TrackedInvite.guild_id == guild_id, TrackedInvite.code == code).values(deleted_at=datetime.now(UTC)))
        await self.session.commit()

    async def record_join(self, guild_id: int, user_id: int, *, inviter_id: int | None,
                          invite_code: str | None, join_type: str, fake: bool) -> InviteJoinEvent | None:
        guild_id = self._id(guild_id, "Guild ID")
        user_id = self._id(user_id, "Member ID")
        inviter_id = self._optional_id(inviter_id, "Inviter ID")
        if invite_code is not None:
            invite_code = self._text(invite_code, "Invite code", 64)
        join_type = self._text(join_type, "Join type", 24)
        existing = await self.session.scalar(select(InviteJoinEvent).where(
            InviteJoinEvent.guild_id == guild_id, InviteJoinEvent.user_id == user_id,
            InviteJoinEvent.left_at.is_(None)).order_by(InviteJoinEvent.joined_at.desc()).limit(1))
        settings = await self.get_invite_settings(guild_id)
        if existing is not None and settings is not None and not settings.count_rejoins:
            return existing
        event = InviteJoinEvent(guild_id=guild_id, user_id=user_id, inviter_id=inviter_id,
                                invite_code=invite_code, join_type=join_type, fake=bool(fake))
        self.session.add(event)
        await self.session.commit()
        return event

    async def record_leave(self, guild_id: int, user_id: int) -> bool:
        guild_id = self._id(guild_id, "Guild ID")
        user_id = self._id(user_id, "Member ID")
        event = await self.session.scalar(select(InviteJoinEvent).where(
            InviteJoinEvent.guild_id == guild_id, InviteJoinEvent.user_id == user_id,
            InviteJoinEvent.left_at.is_(None)).order_by(InviteJoinEvent.joined_at.desc()).limit(1).with_for_update())
        if event is None:
            return False
        event.left_at = datetime.now(UTC)
        await self.session.commit()
        return True

    async def invite_stats(self, guild_id: int) -> dict[str, Any]:
        guild_id = self._id(guild_id, "Guild ID")
        total = await self.session.scalar(select(func.count(InviteJoinEvent.id)).where(InviteJoinEvent.guild_id == guild_id))
        fake = await self.session.scalar(select(func.count(InviteJoinEvent.id)).where(InviteJoinEvent.guild_id == guild_id, InviteJoinEvent.fake.is_(True)))
        left = await self.session.scalar(select(func.count(InviteJoinEvent.id)).where(InviteJoinEvent.guild_id == guild_id, InviteJoinEvent.left_at.is_not(None)))
        rows = list((await self.session.execute(select(InviteJoinEvent.inviter_id, func.count(InviteJoinEvent.id)).where(
            InviteJoinEvent.guild_id == guild_id, InviteJoinEvent.inviter_id.is_not(None)).group_by(
            InviteJoinEvent.inviter_id).order_by(func.count(InviteJoinEvent.id).desc(), InviteJoinEvent.inviter_id.asc()).limit(10))).all())
        return {"total_joins": int(total or 0), "fake_joins": int(fake or 0), "left_members": int(left or 0),
                "retained_joins": int((total or 0) - (left or 0)),
                "top_inviters": [{"user_id": str(uid), "joins": int(count)} for uid, count in rows]}

    async def list_counters(self, guild_id: int, *, enabled_only: bool = False) -> list[GuildCounter]:
        guild_id = self._id(guild_id, "Guild ID")
        statement = select(GuildCounter).where(GuildCounter.guild_id == guild_id)
        if enabled_only: statement = statement.where(GuildCounter.enabled.is_(True))
        result = await self.session.scalars(statement.order_by(GuildCounter.id.asc()).limit(100))
        return list(result.all())

    async def upsert_counter(self, guild_id: int, actor_id: int, channel_id: int, metric: str, label_format: str) -> GuildCounter:
        guild_id = self._id(guild_id, "Guild ID")
        actor_id = self._id(actor_id, "Actor ID")
        channel_id = self._id(channel_id, "Counter channel")
        metric = self._text(metric.casefold(), "Counter metric", 32)
        if metric not in ALLOWED_COUNTER_METRICS:
            raise EngagementError("Unsupported counter metric. Use: " + ", ".join(sorted(ALLOWED_COUNTER_METRICS)) + ".")
        label_format = self._text(label_format, "Counter label", 90)
        if "{value}" not in label_format: raise EngagementError("Counter label must contain the {value} placeholder.")
        item = await self.session.scalar(select(GuildCounter).where(
            GuildCounter.guild_id == guild_id, GuildCounter.channel_id == channel_id, GuildCounter.metric == metric))
        if item is None:
            item = GuildCounter(guild_id=guild_id, channel_id=channel_id, metric=metric, label_format=label_format, updated_by=actor_id)
            self.session.add(item)
        else:
            item.label_format, item.enabled, item.updated_by = label_format, True, actor_id
        await self.session.commit(); await self.session.refresh(item); return item

    async def delete_counter(self, guild_id: int, counter_id: int) -> bool:
        guild_id = self._id(guild_id, "Guild ID"); counter_id = self._id(counter_id, "Counter ID")
        result = await self.session.execute(delete(GuildCounter).where(GuildCounter.guild_id == guild_id, GuildCounter.id == counter_id))
        await self.session.commit(); return bool(result.rowcount)

    async def list_custom_commands(self, guild_id: int) -> list[GuildCustomCommand]:
        guild_id = self._id(guild_id, "Guild ID")
        result = await self.session.scalars(select(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id).order_by(GuildCustomCommand.trigger.asc()).limit(100))
        return list(result.all())

    async def upsert_custom_command(self, guild_id: int, actor_id: int, trigger: str, response: str, cooldown_seconds: int = 0) -> GuildCustomCommand:
        guild_id = self._id(guild_id, "Guild ID"); actor_id = self._id(actor_id, "Actor ID")
        trigger = self._text(trigger.casefold().lstrip(";"), "Custom command trigger", 64)
        if " " in trigger or not trigger.replace("_","").replace("-","").isalnum():
            raise EngagementError("Custom command trigger may contain only letters, numbers, `_` and `-`.")
        response = self._text(response, "Custom command response", 2000)
        if type(cooldown_seconds) is not int or not 0 <= cooldown_seconds <= 3600:
            raise EngagementError("Custom command cooldown must be between 0 and 3600 seconds.")
        item = await self.session.scalar(select(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.trigger == trigger))
        if item is None:
            item = GuildCustomCommand(guild_id=guild_id, trigger=trigger, response=response, cooldown_seconds=cooldown_seconds, created_by=actor_id)
            self.session.add(item)
        else:
            item.response, item.cooldown_seconds, item.enabled = response, cooldown_seconds, True
        await self.session.commit(); await self.session.refresh(item); return item

    async def delete_custom_command(self, guild_id: int, trigger: str) -> bool:
        guild_id = self._id(guild_id, "Guild ID"); trigger = self._text(trigger.casefold().lstrip(";"), "Custom command trigger", 64)
        result = await self.session.execute(delete(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.trigger == trigger))
        await self.session.commit(); return bool(result.rowcount)

    async def get_custom_command(self, guild_id: int, trigger: str) -> GuildCustomCommand | None:
        guild_id = self._id(guild_id, "Guild ID"); trigger = self._text(trigger.casefold().lstrip(";"), "Custom command trigger", 64)
        return await self.session.scalar(select(GuildCustomCommand).where(
            GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.trigger == trigger, GuildCustomCommand.enabled.is_(True)))
