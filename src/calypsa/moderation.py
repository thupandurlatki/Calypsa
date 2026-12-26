"""Discord moderation actions with RBAC, hierarchy checks and durable cases."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import aiohttp
import discord
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import (
    AuditLogEntry, GuildCaseCounter, GuildMuteRoleSettings, GuildWarningPolicy,
    MemberRoleAssignment, ModerationCase, ModerationCaseNote, TemporaryDiscordRole,
)
from calypsa.rbac import RBACService, Subject


class ModerationError(Exception):
    """Raised when a moderation action is not safe or not authorized."""


class ModerationOutcomeUnknown(ModerationError):
    """Raised when Discord may have applied an action but its response was lost/ambiguous."""


class ModerationPartialOutcome(ModerationOutcomeUnknown):
    """Raised when part of a multi-step moderation action applied and needs review."""


def format_moderation_failure(error: ModerationError, *, fallback: str = "Action denied") -> str:
    """Tell moderators whether a failed command is safe to repeat or needs reconciliation."""
    if not isinstance(error, ModerationError):
        raise TypeError("error must be a ModerationError.")
    detail = str(error).strip() or "No additional details were provided."
    if isinstance(error, ModerationPartialOutcome):
        return (
            "Moderation action partially completed. Manual review is required; do not repeat "
            "the action until the member's Discord state and moderation case are reconciled. "
            f"{detail}"
        )
    if isinstance(error, ModerationOutcomeUnknown):
        return (
            "Moderation action outcome is unknown. Inspect Discord and the moderation case "
            "before retrying; do not assume the action was rejected. "
            f"{detail}"
        )
    clean_fallback = fallback.strip() if isinstance(fallback, str) else ""
    if not clean_fallback:
        raise ValueError("fallback must be a non-empty string.")
    return f"{clean_fallback}: {detail}"


def parse_massban_member_ids(value: object) -> list[int]:
    """Parse 1–5 unique positive ASCII Discord snowflakes within PostgreSQL BIGINT."""
    if not isinstance(value, str):
        raise ModerationError("Provide 1–5 comma-separated ASCII decimal member IDs.")
    raw_ids = [item.strip() for item in value.split(",")]
    if not 1 <= len(raw_ids) <= 5 or any(
        not item or (len(item) > 1 and item.startswith("0"))
        or any(char < "0" or char > "9" for char in item)
        for item in raw_ids
    ):
        raise ModerationError("Provide 1–5 comma-separated ASCII decimal member IDs.")
    ids: list[int] = []
    for item in raw_ids:
        if len(item) > 19:
            raise ModerationError("Member IDs must be positive Discord snowflakes within the supported range.")
        user_id = int(item)
        if not 1 <= user_id <= 9_223_372_036_854_775_807:
            raise ModerationError("Member IDs must be positive Discord snowflakes within the supported range.")
        ids.append(user_id)
    if len(set(ids)) != len(ids):
        raise ModerationError("Duplicate member IDs are not allowed.")
    return ids


def validate_timeout_duration(duration: timedelta | None) -> None:
    """Validate Discord timeout bounds independently of Discord/network state."""
    if duration is None or duration <= timedelta(0):
        raise ModerationError("Timeout duration must be greater than zero.")
    if duration > timedelta(days=28):
        raise ModerationError("Discord timeouts cannot exceed 28 days.")


def validate_role_mute_duration(duration: timedelta | None) -> None:
    """Validate the bounded lifetime of a role-based mute."""
    if duration is None or duration < timedelta(minutes=1):
        raise ModerationError("Role mute duration must be at least one minute.")
    if duration > timedelta(days=30):
        raise ModerationError("Role mute duration cannot exceed 30 days.")


_UNSAFE_MUTE_ROLE_PERMISSIONS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "manage_messages", "manage_webhooks", "kick_members", "ban_members",
    "moderate_members",
)


def _validate_mute_role_permissions(role: discord.Role) -> None:
    """Reject a mute role that could grant privileged capabilities."""
    if any(getattr(role.permissions, name, False) for name in _UNSAFE_MUTE_ROLE_PERMISSIONS):
        raise ModerationError(
            "The mute role must not grant administrative or moderation permissions."
        )


class ModerationService:
    """Executes one moderation action and records its lifecycle in PostgreSQL.

    The service commits a pending case before calling Discord, then records the
    outcome. This preserves an audit trail if the process stops during an action.
    """

    REQUIRED_PERMISSIONS = {
        "warn": "moderation.warn",
        "timeout": "moderation.timeout",
        "kick": "moderation.kick",
        "ban": "moderation.ban",
        "softban": "moderation.softban",
    }

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.rbac = RBACService(session)

    async def _next_case_number(self, guild_id: int) -> int:
        # PostgreSQL upsert + row lock prevents duplicate numbers under concurrency.
        statement = (
            insert(GuildCaseCounter)
            .values(guild_id=guild_id, last_case_number=0)
            .on_conflict_do_nothing(index_elements=[GuildCaseCounter.guild_id])
        )
        await self.session.execute(statement)
        counter = await self.session.scalar(
            select(GuildCaseCounter)
            .where(GuildCaseCounter.guild_id == guild_id)
            .with_for_update()
        )
        if counter is None:
            raise ModerationError("Could not allocate a moderation case number.")
        counter.last_case_number += 1
        await self.session.flush()
        return counter.last_case_number

    async def _validate(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: discord.Member,
        action: str,
        duration: timedelta | None,
    ) -> None:
        if action not in self.REQUIRED_PERMISSIONS:
            raise ModerationError("Unsupported moderation action.")
        if actor.guild.id != guild.id or target.guild.id != guild.id:
            raise ModerationError("Actor and target must belong to this guild.")
        bot_member = guild.me
        if bot_member is None:
            raise ModerationError("The bot member is not available in the guild cache.")
        if target.id == actor.id:
            raise ModerationError("You cannot moderate yourself.")
        if target.id == guild.owner_id:
            raise ModerationError("The guild owner cannot be moderated.")
        if target.id == bot_member.id:
            raise ModerationError("The bot cannot moderate itself.")
        if actor.id != guild.owner_id and actor.top_role <= target.top_role:
            raise ModerationError("Your highest Discord role must be above the target's.")
        if action != "warn" and bot_member.top_role <= target.top_role:
            raise ModerationError("The bot's highest Discord role must be above the target's.")

        bot_permissions = bot_member.guild_permissions
        required_discord_permission = {
            "timeout": "moderate_members",
            "kick": "kick_members",
            "ban": "ban_members",
            "softban": "ban_members",
        }.get(action)
        if required_discord_permission:
            if not getattr(bot_permissions, required_discord_permission):
                raise ModerationError(f"The bot is missing the {required_discord_permission} permission.")
            if actor.id != guild.owner_id and not getattr(
                actor.guild_permissions, required_discord_permission
            ):
                raise ModerationError(
                    f"You are missing the Discord {required_discord_permission} permission."
                )

        subject = Subject(
            guild_id=guild.id,
            user_id=actor.id,
            is_guild_owner=(actor.id == guild.owner_id),
        )
        decision = await self.rbac.check(subject, self.REQUIRED_PERMISSIONS[action])
        if not decision.allowed:
            raise ModerationError(f"Missing Calypsa permission: {self.REQUIRED_PERMISSIONS[action]}.")

        assignments = (await self.session.scalars(
            select(MemberRoleAssignment.role_id).where(
                MemberRoleAssignment.guild_id == guild.id,
                MemberRoleAssignment.user_id == target.id,
                (MemberRoleAssignment.expires_at.is_(None))
                | (MemberRoleAssignment.expires_at > datetime.now(UTC)),
            )
        )).all()
        if await self.rbac.is_exempt(guild.id, target.id, set(assignments), "moderation"):
            raise ModerationError("This member is exempt from moderation.")

        if action == "timeout":
            validate_timeout_duration(duration)
        elif duration is not None:
            raise ModerationError("Duration is only supported for timeout actions.")

    async def execute(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: discord.Member,
        action: str,
        reason: str,
        *,
        duration: timedelta | None = None,
    ) -> ModerationCase:
        clean_reason = reason.strip()
        if not clean_reason or len(clean_reason) > 1000:
            raise ModerationError("Reason must contain 1–1000 characters.")
        await self._validate(guild, actor, target, action, duration)

        now = datetime.now(UTC)
        case_number = await self._next_case_number(guild.id)
        case = ModerationCase(
            guild_id=guild.id,
            case_number=case_number,
            target_user_id=target.id,
            moderator_user_id=actor.id,
            action=action,
            reason=clean_reason,
            status="pending",
            duration_seconds=int(duration.total_seconds()) if duration else None,
            expires_at=now + duration if duration else None,
        )
        self.session.add(case)
        await self.session.commit()

        try:
            if action == "timeout":
                await target.timeout(duration, reason=f"Case #{case_number}: {clean_reason}")
            elif action == "kick":
                await target.kick(reason=f"Case #{case_number}: {clean_reason}")
            elif action == "ban":
                await guild.ban(target, reason=f"Case #{case_number}: {clean_reason}")
            elif action == "softban":
                await guild.ban(
                    target,
                    reason=f"Case #{case_number} (softban): {clean_reason}",
                    delete_message_seconds=0,
                )
                try:
                    await guild.unban(target, reason=f"Complete softban for case #{case_number}")
                except discord.HTTPException:
                    case.status = "partial"
                    self.session.add(AuditLogEntry(
                        guild_id=guild.id, event_type="moderation_action",
                        actor_id=actor.id, target_id=target.id, moderation_case_id=case.id,
                        details={"case_number": case_number, "action": action, "status": case.status},
                    ))
                    await self.session.commit()
                    raise ModerationPartialOutcome(
                        f"Softban case #{case_number} partially completed: member was banned "
                        "but Discord rejected the unban. Review and reconcile the member's ban state "
                        "before marking the scheduled action complete or re-queuing it."
                    )
            case.status = "completed"
        except ModerationError:
            raise
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            # Discord 5xx/408 responses can arrive after the remote action was
            # accepted. Treat those as ambiguous, never as a safe-to-retry failure.
            if isinstance(exc, discord.HTTPException) and (exc.status == 408 or exc.status >= 500):
                case.status = "unknown"
                self.session.add(AuditLogEntry(
                    guild_id=guild.id, event_type="moderation_action",
                    actor_id=actor.id, target_id=target.id, moderation_case_id=case.id,
                    details={"case_number": case_number, "action": action, "status": case.status,
                             "discord_http_status": exc.status},
                ))
                await self.session.commit()
                raise ModerationOutcomeUnknown(
                    f"Discord returned HTTP {exc.status}; the action outcome is unknown. "
                    f"Case #{case_number} requires manual state inspection before retrying."
                ) from exc
            case.status = "failed"
            self.session.add(AuditLogEntry(
                guild_id=guild.id, event_type="moderation_action",
                actor_id=actor.id, target_id=target.id, moderation_case_id=case.id,
                details={"case_number": case_number, "action": action, "status": case.status},
            ))
            await self.session.commit()
            raise ModerationError(f"Discord rejected the action; case #{case_number} was marked failed.") from exc
        except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
            case.status = "unknown"
            self.session.add(AuditLogEntry(
                guild_id=guild.id, event_type="moderation_action",
                actor_id=actor.id, target_id=target.id, moderation_case_id=case.id,
                details={"case_number": case_number, "action": action, "status": case.status,
                         "discord_transport_error": type(exc).__name__},
            ))
            await self.session.commit()
            raise ModerationOutcomeUnknown(
                f"Discord connection failed during the action; outcome is unknown. "
                f"Case #{case_number} requires manual state inspection before retrying."
            ) from exc

        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="moderation_action",
            actor_id=actor.id, target_id=target.id, moderation_case_id=case.id,
            details={"case_number": case_number, "action": action, "status": case.status},
        ))
        await self.session.commit()
        if action == "warn":
            await self._maybe_apply_warning_escalation(guild, actor, target)
        return case

    async def configure_mute_role(self, guild: discord.Guild, actor: discord.Member, role: discord.Role):
        if actor.guild.id != guild.id or role.guild.id != guild.id:
            raise ModerationError("The actor and mute role must belong to this server.")
        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_roles:
            raise ModerationError("Calypsa needs Manage Roles to configure a mute role.")
        if actor.id != guild.owner_id and not actor.guild_permissions.manage_roles:
            raise ModerationError("You need Discord Manage Roles to configure a mute role.")
        if role.is_default() or role.managed:
            raise ModerationError("Choose a normal, unmanaged server role.")
        if role >= bot_member.top_role or (actor.id != guild.owner_id and role >= actor.top_role):
            raise ModerationError("The mute role must be below your and Calypsa's highest roles.")
        _validate_mute_role_permissions(role)
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        if not (await self.rbac.check(subject, "moderation.mute_role.manage")).allowed:
            raise ModerationError("Missing Calypsa permission: moderation.mute_role.manage.")
        current = await self.session.get(GuildMuteRoleSettings, guild.id)
        if current is not None and current.role_id != role.id:
            active = await self.session.scalar(select(TemporaryDiscordRole.id).where(
                TemporaryDiscordRole.guild_id == guild.id, TemporaryDiscordRole.role_id == current.role_id,
            ).limit(1))
            if active is not None:
                raise ModerationError("The current mute role still has active assignments; remove or let them expire before changing it.")
        if current is None:
            current = GuildMuteRoleSettings(guild_id=guild.id, role_id=role.id, updated_by=actor.id)
            self.session.add(current)
        else:
            current.role_id, current.updated_by = role.id, actor.id
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="moderation_mute_role_configured", actor_id=actor.id,
            resource_type="discord_role", resource_id=role.id, details={"role_id": role.id},
        ))
        await self.session.commit()
        return current

    async def _validate_mute_role_action(self, guild: discord.Guild, actor: discord.Member, target: discord.Member):
        if actor.guild.id != guild.id or target.guild.id != guild.id:
            raise ModerationError("Actor and target must belong to this server.")
        bot_member = guild.me
        if bot_member is None:
            raise ModerationError("Calypsa's server member is unavailable.")
        if target.id in {actor.id, guild.owner_id, bot_member.id}:
            raise ModerationError("You cannot apply or remove a mute role for yourself, the server owner, or the bot.")
        if actor.id != guild.owner_id and actor.top_role <= target.top_role:
            raise ModerationError("Your highest Discord role must be above the target's.")
        if bot_member.top_role <= target.top_role:
            raise ModerationError("Calypsa's highest Discord role must be above the target's.")
        if not bot_member.guild_permissions.manage_roles:
            raise ModerationError("Calypsa is missing the Discord Manage Roles permission.")
        if actor.id != guild.owner_id and not actor.guild_permissions.manage_roles:
            raise ModerationError("You are missing the Discord Manage Roles permission.")
        settings = await self.session.get(GuildMuteRoleSettings, guild.id)
        if settings is None:
            raise ModerationError("No mute role is configured. Run mute-role setup first.")
        role = guild.get_role(settings.role_id)
        if role is None or role.is_default() or role.managed:
            raise ModerationError("The configured mute role no longer exists or cannot be assigned.")
        if role >= bot_member.top_role or (actor.id != guild.owner_id and role >= actor.top_role):
            raise ModerationError("The configured mute role must remain below your and Calypsa's highest roles.")
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        if not (await self.rbac.check(subject, "moderation.mute_role.manage")).allowed:
            raise ModerationError("Missing Calypsa permission: moderation.mute_role.manage.")
        assignments = (await self.session.scalars(select(MemberRoleAssignment.role_id).where(
            MemberRoleAssignment.guild_id == guild.id, MemberRoleAssignment.user_id == target.id,
            (MemberRoleAssignment.expires_at.is_(None)) | (MemberRoleAssignment.expires_at > datetime.now(UTC)),
        ))).all()
        if await self.rbac.is_exempt(guild.id, target.id, set(assignments), "moderation"):
            raise ModerationError("This member is exempt from moderation.")
        return role

    async def apply_role_mute(self, guild: discord.Guild, actor: discord.Member, target: discord.Member, duration: timedelta, reason: str):
        validate_role_mute_duration(duration)
        clean_reason = reason.strip()
        if not clean_reason or len(clean_reason) > 1000:
            raise ModerationError("Reason must contain 1–1,000 characters.")
        role = await self._validate_mute_role_action(guild, actor, target)
        # A role may become privileged after setup; block new assignments.
        # Manual unmute deliberately remains allowed so an unsafe role can be removed.
        _validate_mute_role_permissions(role)
        # Serialize per-guild timed mute changes before inspecting the unique assignment.
        # The row lock is held through commit, preventing concurrent first-time inserts.
        case_number = await self._next_case_number(guild.id)
        existing = await self.session.scalar(select(TemporaryDiscordRole).where(
            TemporaryDiscordRole.guild_id == guild.id, TemporaryDiscordRole.user_id == target.id,
            TemporaryDiscordRole.role_id == role.id,
        ).with_for_update())
        if role in target.roles and existing is None:
            raise ModerationError("The member already has this role without a Calypsa expiry record; review or remove the manual role first.")
        now = datetime.now(UTC)
        expires_at = now + duration
        case = ModerationCase(
            guild_id=guild.id, case_number=case_number, target_user_id=target.id,
            moderator_user_id=actor.id, action="mute", reason=clean_reason, status="pending",
            duration_seconds=int(duration.total_seconds()), expires_at=expires_at,
        )
        self.session.add(case)
        if existing is None:
            self.session.add(TemporaryDiscordRole(
                guild_id=guild.id, user_id=target.id, role_id=role.id, granted_by=actor.id, expires_at=expires_at,
            ))
        else:
            existing.granted_by, existing.expires_at = actor.id, expires_at
        await self.session.commit()
        try:
            await target.add_roles(role, reason=f"Case #{case_number}: {clean_reason}")
            case.status = "completed"
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            case.status = "partial"
            self.session.add(AuditLogEntry(
                guild_id=guild.id, event_type="moderation_action", actor_id=actor.id,
                target_id=target.id, moderation_case_id=case.id,
                details={"case_number": case_number, "action": "mute", "status": case.status},
            ))
            await self.session.commit()
            raise ModerationPartialOutcome(
                f"Role-mute case #{case_number} has an uncertain Discord outcome; its expiry record "
                "was retained for safe cleanup. Verify whether the role is assigned before retrying."
            ) from exc
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="moderation_action", actor_id=actor.id,
            target_id=target.id, moderation_case_id=case.id,
            details={"case_number": case_number, "action": "mute", "status": case.status,
                     "role_id": role.id, "expires_at": expires_at.isoformat()},
        ))
        await self.session.commit()
        return case

    async def remove_role_mute(self, guild: discord.Guild, actor: discord.Member, target: discord.Member, reason: str = "Manual role unmute"):
        clean_reason = reason.strip()
        if not clean_reason or len(clean_reason) > 1000:
            raise ModerationError("Reason must contain 1–1,000 characters.")
        role = await self._validate_mute_role_action(guild, actor, target)
        # Use the same guild-scoped lock so concurrent apply/remove operations serialize.
        case_number = await self._next_case_number(guild.id)
        existing = await self.session.scalar(select(TemporaryDiscordRole).where(
            TemporaryDiscordRole.guild_id == guild.id, TemporaryDiscordRole.user_id == target.id,
            TemporaryDiscordRole.role_id == role.id,
        ))
        if role not in target.roles and existing is None:
            raise ModerationError("This member does not have the configured mute role.")
        case = ModerationCase(
            guild_id=guild.id, case_number=case_number, target_user_id=target.id,
            moderator_user_id=actor.id, action="unmute", reason=clean_reason, status="pending",
        )
        self.session.add(case)
        await self.session.commit()
        try:
            if role in target.roles:
                await target.remove_roles(role, reason=f"Case #{case_number}: {clean_reason}")
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            now = datetime.now(UTC)
            if existing is None:
                self.session.add(TemporaryDiscordRole(
                    guild_id=guild.id, user_id=target.id, role_id=role.id, granted_by=actor.id, expires_at=now,
                ))
            else:
                existing.expires_at = now
            case.status = "partial"
            self.session.add(AuditLogEntry(
                guild_id=guild.id, event_type="moderation_action", actor_id=actor.id,
                target_id=target.id, moderation_case_id=case.id,
                details={"case_number": case_number, "action": "unmute", "status": case.status},
            ))
            await self.session.commit()
            raise ModerationPartialOutcome(
                f"Role-unmute case #{case_number} has an uncertain Discord outcome; an immediate "
                "expiry retry was queued. Verify the member's current role state before retrying."
            ) from exc
        if existing is not None:
            await self.session.delete(existing)
        case.status = "completed"
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="moderation_action", actor_id=actor.id,
            target_id=target.id, moderation_case_id=case.id,
            details={"case_number": case_number, "action": "unmute", "status": case.status, "role_id": role.id},
        ))
        await self.session.commit()
        return case

    async def get_warning_policy(self, guild_id: int) -> GuildWarningPolicy | None:
        return await self.session.get(GuildWarningPolicy, guild_id)

    async def _serialize_warning_policy_configuration(self, guild_id: int) -> None:
        """Serialize first-time policy creation and concurrent policy updates on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:warning-policy-configuration:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def configure_warning_policy(
        self, guild: discord.Guild, actor: discord.Member, *, enabled: bool,
        threshold: int = 3, window_days: int = 30, timeout_minutes: int = 60,
    ) -> GuildWarningPolicy:
        guild_id = getattr(guild, "id", None)
        actor_id = getattr(actor, "id", None)
        if type(guild_id) is not int or not 1 <= guild_id <= 9_223_372_036_854_775_807:
            raise ValueError("Guild ID must be a positive PostgreSQL BIGINT.")
        if type(actor_id) is not int or not 1 <= actor_id <= 9_223_372_036_854_775_807:
            raise ValueError("Actor ID must be a positive PostgreSQL BIGINT.")
        if getattr(getattr(actor, "guild", None), "id", None) != guild_id:
            raise ModerationError("Actor must belong to the server whose warning policy is being configured.")
        if type(enabled) is not bool:
            raise ValueError("Warning policy enabled flag must be a boolean.")
        if type(threshold) is not int or not 2 <= threshold <= 10:
            raise ValueError("Warning threshold must be an integer between 2 and 10.")
        if type(window_days) is not int or not 1 <= window_days <= 90:
            raise ValueError("Warning window must be an integer between 1 and 90 days.")
        if type(timeout_minutes) is not int or not 1 <= timeout_minutes <= 40320:
            raise ValueError("Escalation timeout must be an integer between 1 and 40,320 minutes.")

        subject = Subject(
            guild_id=guild_id,
            user_id=actor_id,
            is_guild_owner=(actor_id == guild.owner_id),
        )
        if not (await self.rbac.check(subject, "moderation.warning_policy.manage")).allowed:
            raise ModerationError("Missing Calypsa permission: moderation.warning_policy.manage.")

        # Lock before reading the current row. In particular, simultaneous first
        # writes must not both observe an absent row and race on the primary key.
        await self._serialize_warning_policy_configuration(guild_id)
        policy = await self.session.get(GuildWarningPolicy, guild_id)
        previous = None if policy is None else {
            "enabled": policy.enabled,
            "threshold": policy.threshold,
            "window_days": policy.window_seconds // 86400,
            "timeout_minutes": policy.timeout_seconds // 60,
        }
        if policy is None:
            policy = GuildWarningPolicy(guild_id=guild_id)
            self.session.add(policy)
        policy.enabled = enabled
        policy.threshold = threshold
        policy.window_seconds = window_days * 86400
        policy.timeout_seconds = timeout_minutes * 60
        policy.updated_by = actor_id
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="moderation_warning_policy_configured",
            actor_id=actor_id,
            details={
                "previous": previous,
                "enabled": enabled,
                "threshold": threshold,
                "window_days": window_days,
                "timeout_minutes": timeout_minutes,
            },
        ))
        await self.session.commit()
        return policy

    async def _serialize_warning_escalation(self, guild_id: int, target_id: int) -> None:
        """Serialize automatic warning escalations for one guild member on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:warning-escalation:guild:{guild_id}:target:{target_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _maybe_apply_warning_escalation(
        self, guild: discord.Guild, actor: discord.Member, target: discord.Member,
    ) -> None:
        # Read the policy while holding the same guild-scoped lock used by
        # configuration writes. Otherwise an in-flight disable/update can race
        # with an escalation that already loaded the old policy into its ORM session.
        await self._serialize_warning_policy_configuration(guild.id)
        policy = await self.get_warning_policy(guild.id)
        if policy is None or not policy.enabled:
            return
        # Several completed warnings can cross the threshold together. Serialize
        # the threshold check and pending-case insert so only one caller can
        # create the automatic timeout before its durable pending row is visible.
        await self._serialize_warning_escalation(guild.id, target.id)
        cutoff = datetime.now(UTC) - timedelta(seconds=policy.window_seconds)
        warning_count = await self.session.scalar(
            select(func.count(ModerationCase.id)).where(
                ModerationCase.guild_id == guild.id,
                ModerationCase.target_user_id == target.id,
                ModerationCase.action == "warn",
                ModerationCase.status == "completed",
                ModerationCase.created_at >= cutoff,
            )
        )
        if int(warning_count or 0) < policy.threshold:
            return
        already_escalated = await self.session.scalar(
            select(ModerationCase.id).where(
                ModerationCase.guild_id == guild.id,
                ModerationCase.target_user_id == target.id,
                ModerationCase.action == "timeout",
                ModerationCase.reason.like("Automatic warning escalation%"),
                ModerationCase.created_at >= cutoff,
                ModerationCase.status.in_(["pending", "completed", "partial", "unknown"]),
            ).limit(1)
        )
        if already_escalated is not None:
            return
        bot_member = guild.me
        if (
            bot_member is None
            or not bot_member.guild_permissions.moderate_members
            or bot_member.top_role <= target.top_role
            or not actor.guild_permissions.moderate_members
            or not (await self.rbac.check(
                Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id),
                "moderation.timeout",
            )).allowed
        ):
            return

        duration = timedelta(seconds=policy.timeout_seconds)
        case_number = await self._next_case_number(guild.id)
        escalation = ModerationCase(
            guild_id=guild.id, case_number=case_number, target_user_id=target.id,
            moderator_user_id=actor.id, action="timeout",
            reason=f"Automatic warning escalation after {int(warning_count)} warnings.",
            status="pending", duration_seconds=policy.timeout_seconds,
            expires_at=datetime.now(UTC) + duration,
        )
        self.session.add(escalation)
        await self.session.commit()
        escalation_error: dict[str, object] = {}
        try:
            await target.timeout(duration, reason=f"Case #{case_number}: {escalation.reason}")
            escalation.status = "completed"
        except (discord.Forbidden, discord.NotFound):
            # Discord explicitly rejected the action; a future policy run may
            # retry after permissions or hierarchy have been corrected.
            escalation.status = "failed"
        except discord.HTTPException as exc:
            if exc.status == 408 or exc.status >= 500:
                escalation.status = "unknown"
            else:
                escalation.status = "failed"
            escalation_error = {"discord_http_status": exc.status}
        except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
            escalation.status = "unknown"
            escalation_error = {"discord_transport_error": type(exc).__name__}
        else:
            escalation_error = {}
        escalation_details = {
            "case_number": case_number, "warning_count": int(warning_count),
            "threshold": policy.threshold, "timeout_seconds": policy.timeout_seconds,
            "status": escalation.status,
            **escalation_error,
        }
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="moderation_warning_escalation",
            actor_id=actor.id, target_id=target.id, moderation_case_id=escalation.id,
            details=escalation_details,
        ))
        await self.session.commit()

    async def add_case_note(
        self, guild_id: int, case_number: int, author_id: int, note: str,
    ) -> ModerationCaseNote:
        clean = note.strip()
        if not clean or len(clean) > 1000:
            raise ValueError("Case notes must contain 1–1,000 characters.")
        case = await self.session.scalar(select(ModerationCase).where(
            ModerationCase.guild_id == guild_id,
            ModerationCase.case_number == case_number,
        ))
        if case is None:
            raise ValueError("Moderation case not found.")
        item = ModerationCaseNote(
            guild_id=guild_id, case_number=case_number,
            author_user_id=author_id, note=clean,
        )
        self.session.add(item)
        await self.session.commit()
        return item

    async def get_case_notes(
        self, guild_id: int, case_number: int,
    ) -> list[ModerationCaseNote]:
        case_exists = await self.session.scalar(select(ModerationCase.id).where(
            ModerationCase.guild_id == guild_id,
            ModerationCase.case_number == case_number,
        ))
        if case_exists is None:
            raise ValueError("Moderation case not found.")
        result = await self.session.scalars(
            select(ModerationCaseNote).where(
                ModerationCaseNote.guild_id == guild_id,
                ModerationCaseNote.case_number == case_number,
            ).order_by(ModerationCaseNote.created_at, ModerationCaseNote.id)
        )
        return list(result.all())

    async def get_cases(
        self, guild_id: int, *, target_user_id: int | None = None, limit: int = 25
    ) -> list[ModerationCase]:
        if not 1 <= limit <= 100:
            raise ValueError("Case history limit must be between 1 and 100.")
        query = select(ModerationCase).where(ModerationCase.guild_id == guild_id)
        if target_user_id is not None:
            query = query.where(ModerationCase.target_user_id == target_user_id)
        query = query.order_by(ModerationCase.case_number.desc()).limit(limit)
        return list((await self.session.scalars(query)).all())

    async def get_staff_stats(
        self, guild_id: int, *, moderator_user_id: int | None = None
    ) -> list[tuple[int, str, int, datetime]]:
        """Return completed/partial action counts grouped by staff member and action."""
        from sqlalchemy import func

        query = (
            select(
                ModerationCase.moderator_user_id,
                ModerationCase.action,
                func.count(ModerationCase.id),
                func.max(ModerationCase.created_at),
            )
            .where(
                ModerationCase.guild_id == guild_id,
                ModerationCase.status.in_(["completed", "partial"]),
            )
            .group_by(ModerationCase.moderator_user_id, ModerationCase.action)
            .order_by(func.count(ModerationCase.id).desc())
        )
        if moderator_user_id is not None:
            query = query.where(ModerationCase.moderator_user_id == moderator_user_id)
        rows = (await self.session.execute(query)).all()
        return [
            (int(moderator_id), str(action), int(count), latest)
            for moderator_id, action, count, latest in rows
        ]
