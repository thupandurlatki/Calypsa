"""Database-backed AutoMod rules and message enforcement."""
from __future__ import annotations

import re
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, AutoModIncident, AutoModRule, GuildAutoModSettings, MemberRoleAssignment
from calypsa.rbac import RBACService, Subject

_URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\[\]{}]+")
_INVITE_RE = re.compile(r"(?i)(?:discord\.gg/|discord(?:app)?\.com/invite/)")
_CUSTOM_EMOJI_RE = re.compile(r"<a?:[A-Za-z0-9_]+:\d+>")


@dataclass(frozen=True, slots=True)
class AutoModViolation:
    rule_type: str
    reason: str
    rule_id: int | None = None


class MessageRateTracker:
    """Small process-local sliding window; only message timestamps are retained."""

    def __init__(self) -> None:
        self._events: dict[tuple[int, int], deque[float]] = defaultdict(deque)
        self._checks = 0

    def hit(self, guild_id: int, user_id: int, *, threshold: int, window: int,
            now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        cutoff = current - window
        self._checks += 1
        if self._checks % 256 == 0 or len(self._events) > 50000:
            stale = [
                key for key, values in self._events.items()
                if not values or values[-1] < current - 60
            ]
            for key in stale:
                self._events.pop(key, None)
        events = self._events[(guild_id, user_id)]
        while events and events[0] < cutoff:
            events.popleft()
        events.append(current)
        return len(events) >= threshold

    def clear(self) -> None:
        self._events.clear()


_RATE_TRACKER = MessageRateTracker()


def extract_hosts(content: str) -> set[str]:
    hosts: set[str] = set()
    for candidate in _URL_RE.findall(content):
        candidate = candidate.rstrip(".,!?;:)")
        parsed = urlsplit(candidate if "://" in candidate else "//" + candidate)
        host = parsed.hostname
        if not host:
            continue
        try:
            host = host.encode("idna").decode("ascii").lower().rstrip(".")
        except UnicodeError:
            continue
        hosts.add(host)
    return hosts


def domain_matches(host: str, blocked_domain: str) -> bool:
    host = host.lower().rstrip(".")
    blocked_domain = blocked_domain.lower().rstrip(".")
    return host == blocked_domain or host.endswith("." + blocked_domain)


def count_emoji(content: str) -> int:
    custom = len(_CUSTOM_EMOJI_RE.findall(content))
    unicode_count = sum(
        1 for character in content
        if unicodedata.category(character) == "So" and ord(character) >= 0x2300
    )
    return custom + unicode_count


def normalize_rule_value(rule_type: str, value: str) -> str:
    clean = value.strip()
    if rule_type == "keyword":
        clean = clean.casefold()
        if not clean or len(clean) > 100:
            raise ValueError("Keyword must contain 1–100 characters.")
        return clean
    if rule_type == "domain":
        candidate = clean.lower()
        if "://" in candidate or "/" in candidate or " " in candidate:
            raise ValueError("Enter a domain only, without a URL path or protocol.")
        try:
            candidate = candidate.encode("idna").decode("ascii").rstrip(".")
        except UnicodeError as exc:
            raise ValueError("Domain name is invalid.") from exc
        if not candidate or len(candidate) > 253 or "." not in candidate:
            raise ValueError("Enter a valid domain name, such as example.com.")
        label_pattern = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
        if any(not label_pattern.fullmatch(label) for label in candidate.split(".")):
            raise ValueError("Domain name is invalid.")
        return candidate
    raise ValueError("Rule type must be keyword or domain.")


class AutoModService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_settings(self, guild_id: int) -> GuildAutoModSettings | None:
        return await self.session.get(GuildAutoModSettings, guild_id)

    async def set_enabled(self, guild_id: int, actor_id: int, enabled: bool) -> GuildAutoModSettings:
        settings = await self.session.get(GuildAutoModSettings, guild_id)
        if settings is None:
            settings = GuildAutoModSettings(guild_id=guild_id, enabled=enabled, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.enabled = enabled
            settings.updated_by = actor_id
        await self.session.commit()
        return settings

    async def configure(self, guild_id: int, actor_id: int, **values: object) -> GuildAutoModSettings:
        allowed = {
            "spam_threshold", "spam_window_seconds", "mention_limit", "emoji_limit",
            "max_attachments", "block_links", "block_invites",
        }
        unknown = set(values) - allowed
        if unknown:
            raise ValueError("Unsupported AutoMod setting.")
        settings = await self.session.get(GuildAutoModSettings, guild_id)
        if settings is None:
            settings = GuildAutoModSettings(guild_id=guild_id, updated_by=actor_id)
            self.session.add(settings)
        for key, value in values.items():
            if value is not None:
                setattr(settings, key, value)
        settings.updated_by = actor_id
        await self.session.commit()
        return settings

    async def add_rule(self, guild_id: int, rule_type: str, value: str,
                       actor_id: int) -> AutoModRule:
        clean = normalize_rule_value(rule_type, value)
        existing = await self.session.scalar(select(AutoModRule).where(
            AutoModRule.guild_id == guild_id,
            AutoModRule.rule_type == rule_type,
            AutoModRule.value == clean,
        ))
        if existing is not None:
            raise ValueError("That rule already exists.")
        rule = AutoModRule(
            guild_id=guild_id, rule_type=rule_type, value=clean,
            enabled=True, created_by=actor_id,
        )
        self.session.add(rule)
        await self.session.commit()
        return rule

    async def remove_rule(self, guild_id: int, rule_id: int) -> bool:
        rule = await self.session.scalar(select(AutoModRule).where(
            AutoModRule.guild_id == guild_id, AutoModRule.id == rule_id
        ))
        if rule is None:
            return False
        await self.session.delete(rule)
        await self.session.commit()
        return True

    async def list_rules(self, guild_id: int) -> list[AutoModRule]:
        result = await self.session.scalars(
            select(AutoModRule).where(AutoModRule.guild_id == guild_id)
            .order_by(AutoModRule.rule_type, AutoModRule.value)
        )
        return list(result.all())

    async def recent_incidents(self, guild_id: int, limit: int = 10) -> list[AutoModIncident]:
        if not 1 <= limit <= 50:
            raise ValueError("Incident limit must be between 1 and 50.")
        result = await self.session.scalars(
            select(AutoModIncident).where(AutoModIncident.guild_id == guild_id)
            .order_by(AutoModIncident.created_at.desc(), AutoModIncident.id.desc())
            .limit(limit)
        )
        return list(result.all())

    async def inspect_message(
        self, message: discord.Message, *, count_for_spam: bool = True,
        settings: GuildAutoModSettings | None = None,
    ) -> AutoModViolation | None:
        guild = message.guild
        if guild is None or message.author.bot or message.webhook_id is not None:
            return None
        if settings is None:
            settings = await self.get_settings(guild.id)
        if settings is None or not settings.enabled:
            return None

        subject = Subject(
            guild_id=guild.id,
            user_id=message.author.id,
            is_guild_owner=(message.author.id == guild.owner_id),
        )
        rbac = RBACService(self.session)
        if (await rbac.check(subject, "automod.bypass")).allowed:
            return None
        assignments = (await self.session.scalars(select(MemberRoleAssignment.role_id).where(
            MemberRoleAssignment.guild_id == guild.id,
            MemberRoleAssignment.user_id == message.author.id,
            (MemberRoleAssignment.expires_at.is_(None))
            | (MemberRoleAssignment.expires_at > datetime.now(UTC)),
        ))).all()
        if await rbac.is_exempt(
            guild.id, message.author.id, set(assignments), "automod"
        ):
            return None

        content = message.content or ""
        hosts = extract_hosts(content)
        if count_for_spam and _RATE_TRACKER.hit(
            guild.id, message.author.id,
            threshold=settings.spam_threshold, window=settings.spam_window_seconds,
        ):
            return AutoModViolation("anti_spam", "Message rate exceeded the configured threshold.")

        if settings.block_invites and _INVITE_RE.search(content):
            return AutoModViolation("invite_link", "Discord invite links are blocked.")
        if settings.block_links and hosts:
            return AutoModViolation("anti_link", "External links are blocked.")
        rules = await self.list_rules(guild.id)
        for rule in rules:
            if not rule.enabled:
                continue
            if rule.rule_type == "keyword" and rule.value in content.casefold():
                return AutoModViolation("keyword", "Message matched a blocked keyword rule.", rule.id)
            if rule.rule_type == "domain" and any(domain_matches(host, rule.value) for host in hosts):
                return AutoModViolation("blocked_domain", "Message linked to a blocked domain.", rule.id)

        mention_count = (
            len(message.mentions) + len(message.role_mentions) + int(message.mention_everyone)
        )
        if mention_count > settings.mention_limit:
            return AutoModViolation("mention_spam", "Message exceeded the mention limit.")
        if count_emoji(content) > settings.emoji_limit:
            return AutoModViolation("emoji_spam", "Message exceeded the emoji limit.")
        if settings.max_attachments > 0 and len(message.attachments) > settings.max_attachments:
            return AutoModViolation("attachment_limit", "Message exceeded the attachment limit.")
        return None

    async def enforce_message(
        self, message: discord.Message, *, count_for_spam: bool = True,
        settings: GuildAutoModSettings | None = None,
    ) -> AutoModViolation | None:
        violation = await self.inspect_message(
            message, count_for_spam=count_for_spam, settings=settings
        )
        if violation is None or message.guild is None:
            return violation
        action = "deleted"
        try:
            await message.delete(reason=f"Calypsa AutoMod: {violation.reason}")
        except discord.NotFound:
            action = "already_deleted"
        except discord.Forbidden:
            action = "delete_failed_missing_permission"
        except discord.HTTPException:
            action = "delete_failed"
        self.session.add(AutoModIncident(
            guild_id=message.guild.id,
            user_id=message.author.id,
            channel_id=message.channel.id,
            message_id=message.id,
            rule_type=violation.rule_type,
            action=action,
            reason=violation.reason,
            details={
                "rule_id": violation.rule_id,
                "message_length": len(message.content or ""),
                "attachment_count": len(message.attachments),
            },
        ))
        self.session.add(AuditLogEntry(
            guild_id=message.guild.id,
            event_type="automod_violation",
            actor_id=None,
            target_id=message.author.id,
            channel_id=message.channel.id,
            details={
                "rule_type": violation.rule_type,
                "rule_id": violation.rule_id,
                "action": action,
            },
        ))
        await self.session.commit()
        return violation
