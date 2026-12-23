"""Database-backed AutoMod rules and message enforcement."""
from __future__ import annotations

import asyncio
import aiohttp
import re
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import discord
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import (AuditLogEntry, AutoModActionPolicy, AutoModIncident, AutoModRule, GuildAutoModSettings, GuildCaseCounter, MemberRoleAssignment, ModerationCase)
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
        try:
            parsed = urlsplit(candidate if "://" in candidate else "//" + candidate)
            host = parsed.hostname
        except ValueError:
            # Malformed URL syntax (for example an unmatched IPv6 bracket)
            # must not abort AutoMod processing for the entire message.
            continue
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

    async def _serialize_guild_configuration(self, guild_id: int) -> None:
        """Serialize first-time AutoMod settings, rules and action-policy writes on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:automod-configuration:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    def _record_configuration_event(
        self, guild_id: int, actor_id: int, event_type: str,
        details: dict[str, object],
    ) -> None:
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type=event_type,
            actor_id=actor_id,
            details=details,
        ))

    async def get_settings(self, guild_id: int) -> GuildAutoModSettings | None:
        return await self.session.get(GuildAutoModSettings, guild_id)

    async def set_enabled(self, guild_id: int, actor_id: int, enabled: bool) -> GuildAutoModSettings:
        if not isinstance(enabled, bool):
            raise ValueError("AutoMod enabled state must be a boolean.")
        await self._serialize_guild_configuration(guild_id)
        settings = await self.session.get(GuildAutoModSettings, guild_id)
        if settings is None:
            settings = GuildAutoModSettings(guild_id=guild_id, enabled=enabled, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.enabled = enabled
            settings.updated_by = actor_id
        self._record_configuration_event(
            guild_id, actor_id,
            "automod_enabled" if enabled else "automod_disabled",
            {"enabled": enabled},
        )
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
        bounds = {
            "spam_threshold": (2, 15),
            "spam_window_seconds": (3, 60),
            "mention_limit": (1, 20),
            "emoji_limit": (0, 50),
            "max_attachments": (0, 10),
        }
        if not any(value is not None for value in values.values()):
            raise ValueError("Provide at least one AutoMod setting to update.")
        for key, value in values.items():
            if value is None:
                continue
            if key in bounds:
                minimum, maximum = bounds[key]
                if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
                    raise ValueError(
                        f"{key} must be an integer between {minimum} and {maximum}."
                    )
            elif not isinstance(value, bool):
                raise ValueError(f"{key} must be a boolean.")
        await self._serialize_guild_configuration(guild_id)
        settings = await self.session.get(GuildAutoModSettings, guild_id)
        if settings is None:
            settings = GuildAutoModSettings(guild_id=guild_id, updated_by=actor_id)
            self.session.add(settings)
        for key, value in values.items():
            if value is not None:
                setattr(settings, key, value)
        settings.updated_by = actor_id
        self._record_configuration_event(
            guild_id, actor_id, "automod_settings_updated",
            {key: value for key, value in values.items() if value is not None},
        )
        await self.session.commit()
        return settings

    async def add_rule(self, guild_id: int, rule_type: str, value: str,
                       actor_id: int) -> AutoModRule:
        clean = normalize_rule_value(rule_type, value)
        await self._serialize_guild_configuration(guild_id)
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
        self._record_configuration_event(
            guild_id, actor_id, "automod_rule_added",
            {"rule_type": rule_type, "value": clean},
        )
        await self.session.commit()
        return rule

    async def remove_rule(self, guild_id: int, rule_id: int, actor_id: int) -> bool:
        await self._serialize_guild_configuration(guild_id)
        rule = await self.session.scalar(select(AutoModRule).where(
            AutoModRule.guild_id == guild_id, AutoModRule.id == rule_id
        ))
        if rule is None:
            return False
        await self.session.delete(rule)
        self._record_configuration_event(
            guild_id, actor_id, "automod_rule_removed",
            {"rule_id": rule_id, "rule_type": rule.rule_type, "value": rule.value},
        )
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

    ACTION_RULE_TYPES = frozenset({
        "anti_spam", "invite_link", "anti_link", "keyword", "blocked_domain",
        "mention_spam", "emoji_spam", "attachment_limit",
    })

    async def get_action_policy(
        self, guild_id: int, rule_type: str,
    ) -> AutoModActionPolicy | None:
        return await self.session.scalar(select(AutoModActionPolicy).where(
            AutoModActionPolicy.guild_id == guild_id,
            AutoModActionPolicy.rule_type == rule_type,
        ))

    async def list_action_policies(self, guild_id: int) -> list[AutoModActionPolicy]:
        result = await self.session.scalars(
            select(AutoModActionPolicy)
            .where(AutoModActionPolicy.guild_id == guild_id)
            .order_by(AutoModActionPolicy.rule_type)
        )
        return list(result.all())

    async def configure_action_policy(
        self, guild_id: int, actor_id: int, rule_type: str,
        action: str, timeout_minutes: int | None = None,
    ) -> AutoModActionPolicy:
        if rule_type not in self.ACTION_RULE_TYPES:
            raise ValueError("Unsupported AutoMod rule type.")
        if action not in {"delete", "timeout"}:
            raise ValueError("AutoMod action must be delete or timeout.")
        if action == "timeout":
            if (
                isinstance(timeout_minutes, bool)
                or not isinstance(timeout_minutes, int)
                or not 1 <= timeout_minutes <= 40320
            ):
                raise ValueError("Timeout duration must be an integer between 1 and 40,320 minutes.")
            timeout_seconds = timeout_minutes * 60
        else:
            if timeout_minutes is not None:
                raise ValueError("A timeout duration is only valid for the timeout action.")
            timeout_seconds = None

        await self._serialize_guild_configuration(guild_id)
        policy = await self.get_action_policy(guild_id, rule_type)
        if policy is None:
            policy = AutoModActionPolicy(
                guild_id=guild_id, rule_type=rule_type, action=action,
                timeout_seconds=timeout_seconds, updated_by=actor_id,
            )
            self.session.add(policy)
        else:
            policy.action = action
            policy.timeout_seconds = timeout_seconds
            policy.updated_by = actor_id
        self._record_configuration_event(
            guild_id, actor_id, "automod_action_policy_updated",
            {
                "rule_type": rule_type, "action": action,
                "timeout_seconds": timeout_seconds,
            },
        )
        await self.session.commit()
        return policy

    async def _apply_automod_timeout(
        self, message: discord.Message, violation: AutoModViolation,
        timeout_seconds: int,
    ) -> tuple[str, int | None]:
        if (
            type(timeout_seconds) is not int
            or not 60 <= timeout_seconds <= 40_320 * 60
        ):
            # Revalidate persisted action-policy values at the point of use;
            # malformed storage must never create an unbounded/instant timeout.
            return "timeout_skipped", None
        guild = message.guild
        target = message.author
        bot_member = guild.me if guild else None
        if (
            guild is None or not isinstance(target, discord.Member)
            or bot_member is None
            or not bot_member.guild_permissions.moderate_members
            or bot_member.top_role <= target.top_role
        ):
            return "timeout_skipped", None

        statement = (
            insert(GuildCaseCounter)
            .values(guild_id=guild.id, last_case_number=0)
            .on_conflict_do_nothing(index_elements=[GuildCaseCounter.guild_id])
        )
        await self.session.execute(statement)
        counter = await self.session.scalar(
            select(GuildCaseCounter).where(
                GuildCaseCounter.guild_id == guild.id
            ).with_for_update()
        )
        if counter is None:
            return "timeout_skipped", None
        counter.last_case_number += 1
        case_number = counter.last_case_number
        timeout = timedelta(seconds=timeout_seconds)
        reason = f"AutoMod {violation.rule_type}: {violation.reason}"[:1000]
        case = ModerationCase(
            guild_id=guild.id, case_number=case_number,
            target_user_id=target.id, moderator_user_id=bot_member.id,
            action="timeout", reason=reason, status="pending",
            duration_seconds=timeout_seconds,
            expires_at=datetime.now(UTC) + timeout,
        )
        self.session.add(case)
        await self.session.commit()
        try:
            await target.timeout(timeout, reason=f"AutoMod case #{case_number}: {violation.reason}"[:512])
            case.status = "completed"
            result = "timeout_applied"
        except (discord.Forbidden, discord.NotFound):
            # A definitive Discord rejection is safe to classify as failed.
            case.status = "failed"
            result = "timeout_failed"
        except discord.HTTPException as exc:
            if exc.status == 408 or exc.status >= 500:
                case.status = "unknown"
                result = "timeout_unknown"
            else:
                case.status = "failed"
                result = "timeout_failed"
        except (asyncio.TimeoutError, aiohttp.ClientError):
            case.status = "unknown"
            result = "timeout_unknown"
        except Exception:
            # The pending case is already durable and the request reached the
            # external side-effect boundary. Conservatively require inspection.
            case.status = "unknown"
            result = "timeout_unknown"
        await self.session.commit()
        return result, case_number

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
        except discord.HTTPException as exc:
            if exc.status == 408 or exc.status >= 500:
                action = "delete_outcome_unknown"
                delete_error = f"discord_http_{exc.status}"
            else:
                action = "delete_failed"
                delete_error = f"discord_http_{exc.status}"
        except (asyncio.TimeoutError, aiohttp.ClientError, ConnectionError, OSError) as exc:
            action = "delete_outcome_unknown"
            delete_error = type(exc).__name__
        except Exception as exc:
            # A delete request may have reached Discord even if a wrapper or
            # transport failed unexpectedly. Preserve an explicit unknown state.
            action = "delete_outcome_unknown"
            delete_error = type(exc).__name__

        delete_action = action
        delete_error: str | None = None
        case_number = None
        policy = await self.get_action_policy(message.guild.id, violation.rule_type)
        if policy is not None and policy.action == "timeout" and policy.timeout_seconds:
            action, case_number = await self._apply_automod_timeout(
                message, violation, policy.timeout_seconds
            )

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
                "message_delete_action": delete_action,
                "message_delete_error": delete_error,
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
                "message_delete_error": delete_error,
            },
        ))
        await self.session.commit()
        return violation
