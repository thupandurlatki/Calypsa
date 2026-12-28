"""Anti-raid, anti-nuke and honeypot detection primitives."""
from __future__ import annotations

import math
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime

import discord
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildSecuritySettings, SecurityAllowlist, SecurityIncident


class SecurityError(Exception):
    """Raised when a security configuration or operation is invalid."""


class SecurityEventTracker:
    """Process-local sliding windows and alert cooldowns; stores IDs/timestamps only."""

    def __init__(self, *, max_keys: int = 50_000) -> None:
        if isinstance(max_keys, bool) or not isinstance(max_keys, int) or max_keys < 1:
            raise ValueError("Security tracker capacity must be a positive integer.")
        self._max_keys = max_keys
        self._events: OrderedDict[tuple[object, ...], deque[float]] = OrderedDict()
        self._alert_expiry: OrderedDict[tuple[object, ...], float] = OrderedDict()
        self._checks = 0

    @staticmethod
    def _validate_key(key: tuple[object, ...]) -> None:
        if not isinstance(key, tuple) or not key:
            raise ValueError("Security tracker key must be a non-empty tuple.")
        try:
            hash(key)
        except TypeError as exc:
            raise ValueError("Security tracker key must contain only hashable values.") from exc

    @staticmethod
    def _validate_integer(
        value: int, label: str, minimum: int, maximum: int | None = None,
    ) -> None:
        if (
            isinstance(value, bool) or not isinstance(value, int) or value < minimum
            or (maximum is not None and value > maximum)
        ):
            if maximum is not None:
                requirement = f"an integer between {minimum} and {maximum}"
            else:
                requirement = f"an integer greater than or equal to {minimum}"
            raise ValueError(f"{label} must be {requirement}.")

    @staticmethod
    def _validated_now(now: float | None) -> float:
        if now is None:
            return time.monotonic()
        if isinstance(now, bool) or not isinstance(now, (int, float)):
            raise ValueError("Tracker time must be a finite number.")
        try:
            current = float(now)
        except (OverflowError, ValueError) as exc:
            raise ValueError("Tracker time must be a finite number.") from exc
        if not math.isfinite(current):
            raise ValueError("Tracker time must be a finite number.")
        return current

    def hit(
        self, key: tuple[object, ...], *, threshold: int, window: int,
        now: float | None = None,
    ) -> bool:
        self._validate_key(key)
        self._validate_integer(threshold, "Event threshold", 1, 100)
        self._validate_integer(window, "Event window", 1, 120)
        current = self._validated_now(now)
        events = self._events.get(key)
        if events is None:
            if len(self._events) >= self._max_keys:
                # Event-window state and alert cooldown state have independent
                # lifetimes. Evicting a burst window must not reset an active
                # alert cooldown for the same key.
                self._events.popitem(last=False)
            events = deque(maxlen=100)
            self._events[key] = events
        else:
            self._events.move_to_end(key)
        cutoff = current - window
        while events and events[0] < cutoff:
            events.popleft()
        events.append(current)
        self._checks += 1
        if self._checks % 256 == 0:
            stale = [item for item, values in self._events.items()
                     if not values or values[-1] < current - 120]
            for item in stale:
                self._events.pop(item, None)
        return len(events) >= threshold

    def alert_ready(
        self, key: tuple[object, ...], *, cooldown: int = 60,
        now: float | None = None,
    ) -> bool:
        self._validate_key(key)
        self._validate_integer(cooldown, "Alert cooldown", 0)
        current = self._validated_now(now)
        expiry = self._alert_expiry.get(key)
        if expiry is not None and current < expiry:
            self._alert_expiry.move_to_end(key)
            return False
        if key not in self._alert_expiry and len(self._alert_expiry) >= self._max_keys:
            # Alert cooldowns are security suppression state, not disposable LRU
            # cache entries. Reclaim only expired keys; if every slot is still
            # active, fail closed and suppress this new alert rather than
            # evicting another incident's cooldown under key-churn pressure.
            expired = [
                existing for existing, expires_at in self._alert_expiry.items()
                if expires_at <= current
            ]
            for existing in expired:
                self._alert_expiry.pop(existing, None)
            if len(self._alert_expiry) >= self._max_keys:
                return False
        self._alert_expiry[key] = current + cooldown
        self._alert_expiry.move_to_end(key)
        self._checks += 1
        if self._checks % 256 == 0:
            stale = [
                item for item, expires_at in self._alert_expiry.items()
                if expires_at <= current
            ]
            for item in stale:
                self._alert_expiry.pop(item, None)
        return True

    def clear(self) -> None:
        self._events.clear()
        self._alert_expiry.clear()


SECURITY_TRACKER = SecurityEventTracker()


class SecurityService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _serialize_guild_settings(self, guild_id: int) -> None:
        """Serialize first-time and concurrent guild security setting updates on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:security-settings:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_allowlist_member(self, guild_id: int, user_id: int) -> None:
        """Serialize add/remove operations for one guild member's security allowlist entry."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:security-allowlist:guild:{guild_id}:user:{user_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def get_settings(self, guild_id: int) -> GuildSecuritySettings | None:
        self._validate_positive_id(guild_id, "Guild ID")
        return await self.session.get(GuildSecuritySettings, guild_id)

    async def _settings(self, guild_id: int, actor_id: int) -> GuildSecuritySettings:
        settings = await self.get_settings(guild_id)
        if settings is None:
            settings = GuildSecuritySettings(guild_id=guild_id, updated_by=actor_id)
            self.session.add(settings)
            await self.session.flush()
        settings.updated_by = actor_id
        return settings

    def _record_configuration_audit(
        self, guild_id: int, actor_id: int, event_type: str,
        *, target_id: int | None = None, channel_id: int | None = None,
        details: dict[str, object] | None = None,
    ) -> None:
        """Add an actor-attributed audit row to the current mutation transaction."""
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=target_id, channel_id=channel_id,
            resource_type="security_configuration", resource_id=guild_id,
            details=details or {},
        ))

    @staticmethod
    def _validate_positive_id(value: int, label: str) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise SecurityError(f"{label} must be a positive integer.")

    @classmethod
    def _validate_configuration_identity(cls, guild_id: int, actor_id: int) -> None:
        cls._validate_positive_id(guild_id, "Guild ID")
        cls._validate_positive_id(actor_id, "Actor ID")

    @staticmethod
    def _validate_optional_integer(value: int | None, label: str, minimum: int, maximum: int) -> None:
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
            or not minimum <= value <= maximum
        ):
            raise SecurityError(f"{label} must be an integer between {minimum} and {maximum}.")

    @staticmethod
    def _validate_enabled(enabled: bool | None) -> None:
        if enabled is not None and not isinstance(enabled, bool):
            raise SecurityError("Enabled must be a boolean value.")

    @staticmethod
    def _validate_channel_id(channel_id: int | None) -> None:
        if channel_id is not None and (
            isinstance(channel_id, bool) or not isinstance(channel_id, int) or channel_id <= 0
        ):
            raise SecurityError("Channel ID must be a positive integer or None.")

    async def configure_raid(
        self, guild_id: int, actor_id: int, *, enabled: bool | None = None,
        threshold: int | None = None, window: int | None = None,
    ) -> GuildSecuritySettings:
        self._validate_configuration_identity(guild_id, actor_id)
        self._validate_enabled(enabled)
        self._validate_optional_integer(threshold, "Raid threshold", 2, 100)
        self._validate_optional_integer(window, "Raid window", 3, 120)
        await self._serialize_guild_settings(guild_id)
        settings = await self._settings(guild_id, actor_id)
        if enabled is not None:
            settings.raid_enabled = enabled
        if threshold is not None:
            settings.raid_join_threshold = threshold
        if window is not None:
            settings.raid_window_seconds = window
        self._record_configuration_audit(
            guild_id, actor_id, "security_raid_config_updated",
            details={"enabled": settings.raid_enabled,
                     "threshold": settings.raid_join_threshold,
                     "window_seconds": settings.raid_window_seconds},
        )
        await self.session.commit()
        return settings

    async def configure_anti_nuke(
        self, guild_id: int, actor_id: int, *, enabled: bool | None = None,
        threshold: int | None = None, window: int | None = None,
    ) -> GuildSecuritySettings:
        self._validate_configuration_identity(guild_id, actor_id)
        self._validate_enabled(enabled)
        self._validate_optional_integer(threshold, "Anti-nuke threshold", 2, 20)
        self._validate_optional_integer(window, "Anti-nuke window", 3, 120)
        await self._serialize_guild_settings(guild_id)
        settings = await self._settings(guild_id, actor_id)
        if enabled is not None:
            settings.anti_nuke_enabled = enabled
        if threshold is not None:
            settings.nuke_action_threshold = threshold
        if window is not None:
            settings.nuke_window_seconds = window
        self._record_configuration_audit(
            guild_id, actor_id, "security_anti_nuke_config_updated",
            details={"enabled": settings.anti_nuke_enabled,
                     "threshold": settings.nuke_action_threshold,
                     "window_seconds": settings.nuke_window_seconds},
        )
        await self.session.commit()
        return settings

    async def set_alert_channel(
        self, guild_id: int, actor_id: int, channel_id: int | None
    ) -> GuildSecuritySettings:
        self._validate_configuration_identity(guild_id, actor_id)
        self._validate_channel_id(channel_id)
        await self._serialize_guild_settings(guild_id)
        settings = await self._settings(guild_id, actor_id)
        settings.alert_channel_id = channel_id
        self._record_configuration_audit(
            guild_id, actor_id, "security_alert_channel_updated",
            channel_id=channel_id, details={"enabled": channel_id is not None},
        )
        await self.session.commit()
        return settings

    async def set_honeypot_channel(
        self, guild_id: int, actor_id: int, channel_id: int | None
    ) -> GuildSecuritySettings:
        self._validate_configuration_identity(guild_id, actor_id)
        self._validate_channel_id(channel_id)
        await self._serialize_guild_settings(guild_id)
        settings = await self._settings(guild_id, actor_id)
        settings.honeypot_channel_id = channel_id
        self._record_configuration_audit(
            guild_id, actor_id, "security_honeypot_channel_updated",
            channel_id=channel_id, details={"enabled": channel_id is not None},
        )
        await self.session.commit()
        return settings

    async def is_allowlisted(self, guild_id: int, user_id: int) -> bool:
        self._validate_positive_id(guild_id, "Guild ID")
        self._validate_positive_id(user_id, "Member ID")
        result = await self.session.scalar(select(SecurityAllowlist.id).where(
            SecurityAllowlist.guild_id == guild_id,
            SecurityAllowlist.user_id == user_id,
        ).limit(1))
        return result is not None

    async def add_allowlist(
        self, guild_id: int, user_id: int, actor_id: int, reason: str | None = None
    ) -> SecurityAllowlist:
        self._validate_configuration_identity(guild_id, actor_id)
        self._validate_positive_id(user_id, "Member ID")
        await self._serialize_allowlist_member(guild_id, user_id)
        if reason is not None and not isinstance(reason, str):
            raise SecurityError("Allowlist reason must be a string or None.")
        if reason is not None and len(reason) > 500:
            raise SecurityError("Allowlist reason cannot exceed 500 characters.")
        existing = await self.session.scalar(select(SecurityAllowlist).where(
            SecurityAllowlist.guild_id == guild_id,
            SecurityAllowlist.user_id == user_id,
        ))
        if existing is not None:
            raise SecurityError("That member is already on the security allowlist.")
        item = SecurityAllowlist(
            guild_id=guild_id, user_id=user_id, created_by=actor_id, reason=reason,
        )
        self.session.add(item)
        self._record_configuration_audit(
            guild_id, actor_id, "security_allowlist_member_added",
            target_id=user_id, details={"reason_provided": reason is not None},
        )
        await self.session.commit()
        return item

    async def remove_allowlist(
        self, guild_id: int, user_id: int, actor_id: int,
    ) -> bool:
        self._validate_configuration_identity(guild_id, actor_id)
        self._validate_positive_id(user_id, "Member ID")
        await self._serialize_allowlist_member(guild_id, user_id)
        result = await self.session.execute(delete(SecurityAllowlist).where(
            SecurityAllowlist.guild_id == guild_id,
            SecurityAllowlist.user_id == user_id,
        ))
        removed = bool(result.rowcount)
        if removed:
            self._record_configuration_audit(
                guild_id, actor_id, "security_allowlist_member_removed",
                target_id=user_id,
            )
        await self.session.commit()
        return removed

    async def record_incident(
        self, guild_id: int, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        details: dict[str, object] | None = None,
    ) -> tuple[SecurityIncident, int | None]:
        self._validate_positive_id(guild_id, "Guild ID")
        for value, label in (
            (actor_id, "Actor ID"), (target_id, "Target ID"), (channel_id, "Channel ID"),
        ):
            if value is not None:
                self._validate_positive_id(value, label)
        if not isinstance(event_type, str) or not 1 <= len(event_type) <= 40:
            raise SecurityError("Security event type must contain 1–40 characters.")
        if details is not None and not isinstance(details, dict):
            raise SecurityError("Security incident details must be a dictionary or None.")
        settings = await self.get_settings(guild_id)
        incident = SecurityIncident(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=target_id, channel_id=channel_id, details=details or {},
        )
        self.session.add(incident)
        await self.session.commit()
        return incident, settings.alert_channel_id if settings else None

    async def recent_incidents(self, guild_id: int, limit: int = 10) -> list[SecurityIncident]:
        self._validate_positive_id(guild_id, "Guild ID")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
            raise SecurityError("Incident limit must be an integer between 1 and 25.")
        result = await self.session.scalars(
            select(SecurityIncident).where(SecurityIncident.guild_id == guild_id)
            .order_by(SecurityIncident.created_at.desc(), SecurityIncident.id.desc())
            .limit(limit)
        )
        return list(result.all())


async def send_security_alert(
    guild: discord.Guild, channel_id: int | None, incident: SecurityIncident
) -> None:
    if channel_id is None:
        return
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        return
    embed = discord.Embed(
        title="Security Alert",
        description=f"**Event:** {incident.event_type.replace('_', ' ').title()}",
        color=discord.Color.red(),
        timestamp=incident.created_at or datetime.now(UTC),
    )
    if incident.actor_id is not None:
        embed.add_field(name="Actor", value=f"<@{incident.actor_id}> ({incident.actor_id})", inline=False)
    if incident.target_id is not None:
        embed.add_field(name="Target", value=f"<@{incident.target_id}> ({incident.target_id})", inline=False)
    if incident.channel_id is not None:
        embed.add_field(name="Channel", value=f"<#{incident.channel_id}>", inline=False)
    # Discord embeds allow at most 25 fields and 6,000 aggregate characters.
    # Keep the core incident identity fields and fit untrusted metadata into the
    # remaining field/character budget instead of silently losing the whole alert.
    remaining_fields = 25 - len(embed.fields)
    remaining_chars = 5900 - len(embed)
    for key, value in incident.details.items():
        if remaining_fields <= 0 or remaining_chars <= 1:
            break
        name = str(key).replace("_", " ").title()[:256] or "Detail"
        name_budget = min(len(name), max(1, remaining_chars - 1))
        name = name[:name_budget]
        value_budget = min(1024, remaining_chars - len(name))
        if value_budget < 1:
            break
        rendered_value = str(value)[:value_budget] or "—"
        embed.add_field(name=name, value=rendered_value, inline=True)
        remaining_chars -= len(name) + len(rendered_value)
        remaining_fields -= 1
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        return
