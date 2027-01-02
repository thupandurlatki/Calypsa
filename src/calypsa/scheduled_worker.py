"""Supervised worker for explicitly registered scheduled job handlers.

Before invoking an external-effect handler, the worker persists a
delivery-start marker. Ambiguous outcomes and expired leases after that marker
become delivery_unknown rather than being replayed. Non-external handlers and
external jobs that have not crossed the marker retain bounded recovery.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord

from sqlalchemy import select

from calypsa.channel_management import ChannelManagementError, ChannelManagementService, is_slowmode_channel, lockdown_channel_order
from calypsa.community import CommunityService
from calypsa.community_workflows import CommunityWorkflowService
from calypsa.database import Database
from calypsa.massban_approvals import MassbanApprovalError, MassbanExecutionOutcomeUnknown, execute_approved_massban
from calypsa.models import AuditLogEntry, ChannelLockState
from calypsa.moderation import ModerationError, ModerationOutcomeUnknown, ModerationService
from calypsa.rbac import RBACService, Subject
from calypsa.role_lifecycle import (
    RoleLifecycleService, discord_role_outcome_is_ambiguous, temporary_role_grant_is_safe,
)
from calypsa.security import QuarantineService
from calypsa.structure_recovery import recovery_outcome_is_ambiguous, restore_structure_snapshot, StructureRecoveryService
from calypsa.voice_support import run_voice_loopback_test
from calypsa.scheduler import EXTERNAL_EFFECT_JOB_TYPES, SchedulerError, SchedulerService

if TYPE_CHECKING:
    from discord.ext.commands import Bot

log = logging.getLogger(__name__)

JobHandler = Callable[[int, dict[str, object], int], Awaitable[int | None]]


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    id: int
    guild_id: int
    job_type: str
    payload: dict[str, object]
    lease_token: str


class ScheduledJobWorker:
    """Polls the durable queue and dispatches only registered handlers."""

    def __init__(
        self,
        bot: Bot,
        database: Database,
        *,
        poll_interval: float = 3.0,
        lease_seconds: int = 120,
        batch_size: int = 5,
    ) -> None:
        if poll_interval < 0.5 or poll_interval > 60:
            raise ValueError("Poll interval must be between 0.5 and 60 seconds.")
        if not 30 <= lease_seconds <= 900:
            raise ValueError("Lease duration must be between 30 and 900 seconds.")
        if not 1 <= batch_size <= 20:
            raise ValueError("Batch size must be between 1 and 20.")
        self.bot = bot
        self.database = database
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.batch_size = batch_size
        self.handlers: dict[str, JobHandler] = {
            "send_message": self._send_message,
            "moderation_action": self._execute_moderation_action,
            "channel_action": self._execute_channel_action,
            "massban_execute": self._execute_approved_massban,
            "role_action": self._execute_role_action,
            "structure_restore": self._execute_structure_restore,
            "security_action": self._execute_security_action,
            "voice_test": self._execute_voice_test,
            "community_poll_create": self._execute_poll_create,
            "community_giveaway_create": self._execute_giveaway_create,
            "ticket_close": self._execute_ticket_close,
        }
        self._stopping = asyncio.Event()
        self._last_retention_cleanup = 0.0
        self._discord_role_action_locks: dict[int, asyncio.Lock] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        """Register a trusted handler at startup; never from job payload data."""
        if not job_type or not job_type.replace("_", "").isalnum() or len(job_type) > 50:
            raise ValueError("Invalid scheduled job type.")
        if job_type in self.handlers:
            raise ValueError(f"Handler already registered for job type: {job_type}")
        self.handlers[job_type] = handler

    async def _send_message(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        channel_id = payload.get("channel_id")
        content = payload.get("content")
        if not isinstance(channel_id, int) or isinstance(channel_id, bool) or channel_id <= 0:
            raise SchedulerError("Scheduled message has an invalid channel ID.")
        if not isinstance(content, str) or not content.strip() or len(content) > 2000:
            raise SchedulerError("Scheduled message content must contain 1–2000 characters.")

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("Target server is unavailable.")
        channel_lookup = getattr(guild, "get_channel_or_thread", guild.get_channel)
        channel = channel_lookup(channel_id)
        if channel is None or not callable(getattr(channel, "send", None)):
            raise SchedulerError("Target channel is unavailable or cannot receive messages.")
        channel_guild = getattr(channel, "guild", None)
        if channel_guild is None or channel_guild.id != guild_id:
            raise SchedulerError("Target channel does not belong to the scheduled server.")
        message = await channel.send(
            content,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        message_id = getattr(message, "id", None)
        if not isinstance(message_id, int) or isinstance(message_id, bool):
            raise RuntimeError("Discord did not return a message ID after sending.")
        return message_id

    async def _execute_approved_massban(
        self, guild_id: int, payload: dict[str, object], job_id: int,
    ) -> None:
        """Hand an independently approved dashboard massban to the bot's live Discord client."""
        request_id = payload.get("request_id")
        reviewer_id = payload.get("reviewer_id")
        if (
            type(request_id) is not int or request_id <= 0
            or type(reviewer_id) is not int or reviewer_id <= 0
        ):
            raise SchedulerError("Dashboard massban execution payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("Target server is not currently available to Calypsa.")
        reviewer = guild.get_member(reviewer_id)
        if reviewer is None:
            try:
                reviewer = await guild.fetch_member(reviewer_id)
            except discord.NotFound:
                raise SchedulerError("The approving reviewer is no longer in the server.") from None
        if self.database is None:
            raise SchedulerError("Database is unavailable for massban execution.")
        try:
            outcome = await execute_approved_massban(
                self.database, guild=guild, reviewer=reviewer, request_id=request_id,
            )
        except MassbanExecutionOutcomeUnknown:
            # A target was started or Discord may have applied a ban before
            # the per-target result could be persisted. Keep this distinct from
            # a definite approval/preflight rejection.
            raise
        except MassbanApprovalError as exc:
            raise SchedulerError(str(exc)) from None
        if outcome is None:
            raise SchedulerError(
                "Approved massban could not be claimed; inspect its state and reviewer permissions."
            )
        status, results = outcome
        succeeded = sum(item.get("status") == "completed" for item in results)
        log.info(
            "Dashboard massban job %s finished for guild %s: request=%s status=%s targets=%s completed=%s",
            job_id, guild_id, request_id, status, len(results), succeeded,
        )

    async def _execute_moderation_action(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        actor_id, target_id, action, reason = payload.get("actor_id"), payload.get("target_user_id"), payload.get("action"), payload.get("reason")
        duration_seconds = payload.get("duration_seconds")
        if (
            type(actor_id) is not int or actor_id <= 0
            or type(target_id) is not int or target_id <= 0
            or not isinstance(action, str) or action not in {"warn", "timeout", "kick", "ban", "softban"}
            or not isinstance(reason, str) or not reason.strip() or len(reason) > 1000
            or any(ord(character) < 32 or ord(character) == 127 for character in reason)
            or (duration_seconds is not None and (type(duration_seconds) is not int or not 1 <= duration_seconds <= 2_419_200))
            or (action == "timeout") != (duration_seconds is not None)
        ):
            raise SchedulerError("Dashboard moderation action payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("The target server is no longer available to Calypsa.")

        async def current_member(user_id: int, label: str) -> discord.Member:
            # Always fetch from Discord instead of trusting a possibly stale gateway cache:
            # role hierarchy, permission flags and guild membership must be current at execution.
            try:
                return await guild.fetch_member(user_id)
            except discord.NotFound:
                raise SchedulerError(f"The dashboard {label} is no longer in this server.") from None
            except discord.HTTPException:
                raise SchedulerError(f"Calypsa could not verify the dashboard {label}'s current server membership.") from None

        actor = await current_member(actor_id, "operator")
        target = await current_member(target_id, "target member")
        async with self.database.session() as session:
            case = await ModerationService(session).execute(
                guild, actor, target, action, reason.strip(),
                duration=timedelta(seconds=duration_seconds) if duration_seconds is not None else None,
            )
        return int(case.case_number)

    async def _execute_channel_action(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        actor_id, action = payload.get("actor_id"), payload.get("action")
        channel_id, amount, slowmode_seconds = payload.get("channel_id"), payload.get("amount"), payload.get("slowmode_seconds")
        valid = {"lock","unlock","purge","slowmode","lockdown_full","lockdown_slow","lockdown_disable"}
        if type(actor_id) is not int or actor_id <= 0 or not isinstance(action, str) or action not in valid:
            raise SchedulerError("Dashboard channel action payload is invalid.")
        if action in {"lock","unlock","purge","slowmode"} and (type(channel_id) is not int or channel_id <= 0):
            raise SchedulerError("A valid channel ID is required.")
        if action.startswith("lockdown_") and channel_id is not None:
            raise SchedulerError("Server-wide lockdown actions do not target one channel.")
        if action == "purge" and (type(amount) is not int or not 1 <= amount <= 100):
            raise SchedulerError("Purge amount must be between 1 and 100.")
        if action in {"slowmode","lockdown_slow"} and (type(slowmode_seconds) is not int or not 0 <= slowmode_seconds <= 21_600):
            raise SchedulerError("Slowmode must be between 0 and 21600 seconds.")
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("The target server is no longer available to Calypsa.")
        actor = guild.get_member(actor_id)
        if actor is None:
            try:
                actor = await guild.fetch_member(actor_id)
            except discord.NotFound:
                raise SchedulerError("The dashboard operator is no longer in the server.") from None
            except discord.HTTPException:
                raise SchedulerError("Calypsa could not verify the operator's current server membership.") from None
        if action.startswith("lockdown_"):
            async with self.database.session() as session:
                decision = await RBACService(session).check(
                    Subject(guild_id=guild_id, user_id=actor_id, is_guild_owner=actor_id == guild.owner_id),
                    "channels.lockdown",
                )
            if not decision.allowed:
                raise SchedulerError("Missing Calypsa permission: channels.lockdown.")
        if action in {"lock","unlock","purge","slowmode"}:
            channel = guild.get_channel(channel_id)
            if channel is None:
                raise SchedulerError("Target channel no longer exists.")
            async with self.database.session() as session:
                service = ChannelManagementService(session)
                if action == "lock":
                    existing = await session.scalar(select(ChannelLockState.id).where(
                        ChannelLockState.guild_id == guild_id, ChannelLockState.channel_id == channel_id,
                    ))
                    if existing is not None:
                        return channel_id
                    await service.lock(channel, actor)
                elif action == "unlock":
                    await service.unlock(channel, actor)
                elif action == "purge":
                    if not isinstance(channel, discord.TextChannel):
                        raise SchedulerError("Purge is only supported in text channels.")
                    await service.purge(channel, actor, amount)
                else:
                    if not is_slowmode_channel(channel):
                        raise SchedulerError("Slowmode is only supported in text, announcement, forum or media channels.")
                    await service.slowmode(channel, actor, slowmode_seconds)
            return channel_id
        if action == "lockdown_disable":
            async with self.database.session() as session:
                service = ChannelManagementService(session)
                _restored, lock_failures = await service.unlock_all(
                    guild, actor, allow_lockdown=True,
                )
                _slowmode_restored, slowmode_failures = await service.restore_lockdown_slowmodes(
                    guild, actor, allow_lockdown=True,
                )
            failures = [*lock_failures, *slowmode_failures]
            if failures:
                raise ChannelManagementError(
                    "Disable lockdown partially completed; inspect affected channel locks and slowmode backups before retrying."
                )
            return guild_id
        channels = (
            lockdown_channel_order(guild.channels)
            if action == "lockdown_full"
            else [channel for channel in guild.channels if is_slowmode_channel(channel)]
        )
        if not channels:
            raise SchedulerError("No channels are available for this lockdown action.")
        failures: list[str] = []
        semaphore = asyncio.Semaphore(5)
        async def one(channel: discord.abc.GuildChannel) -> None:
            async with semaphore:
                try:
                    async with self.database.session() as session:
                        if action == "lockdown_full":
                            existing = await session.scalar(select(ChannelLockState.id).where(
                                ChannelLockState.guild_id == guild_id, ChannelLockState.channel_id == channel.id,
                            ))
                            if existing is not None:
                                return
                            await ChannelManagementService(session).lock(
                                channel, actor, allow_lockdown=True,
                            )
                        else:
                            await ChannelManagementService(session).lockdown_slowmode(
                                channel, actor, slowmode_seconds,
                            )
                except Exception as exc:
                    failures.append(f"{channel.id}: {str(exc)[:180]}")
        if action == "lockdown_full":
            # Complete every child-channel snapshot before changing category
            # overwrites; sorting alone is insufficient with concurrent tasks.
            ordinary_channels = [
                channel for channel in channels
                if not isinstance(channel, discord.CategoryChannel)
            ]
            category_channels = [
                channel for channel in channels
                if isinstance(channel, discord.CategoryChannel)
            ]
            await asyncio.gather(*(one(ch) for ch in ordinary_channels))
            await asyncio.gather(*(one(ch) for ch in category_channels))
        else:
            await asyncio.gather(*(one(ch) for ch in channels))
        if failures:
            raise ChannelManagementError("Lockdown partially completed; one or more channels need inspection.")
        return guild_id

    async def _execute_discord_member_role_change(
        self, guild_id: int, payload: dict[str, object], job_id: int,
    ) -> int:
        actor_id = payload.get("actor_id")
        target_user_id = payload.get("target_user_id")
        role_id = payload.get("role_id")
        action = payload.get("action")
        reason = payload.get("reason")
        if (
            type(actor_id) is not int or actor_id <= 0
            or type(target_user_id) is not int or target_user_id <= 0
            or type(role_id) is not int or role_id <= 0
            or action not in {"assign_member", "revoke_member"}
            or not isinstance(reason, str) or not reason.strip() or len(reason) > 1000
            or any(ord(character) < 32 or ord(character) == 127 for character in reason)
            or actor_id == target_user_id
        ):
            raise SchedulerError("Dashboard Discord member-role payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        bot_user = self.bot.user
        if guild is None or bot_user is None:
            raise SchedulerError("The target server or Calypsa identity is unavailable.")
        if target_user_id == guild.owner_id or target_user_id == bot_user.id:
            raise SchedulerError("Discord roles cannot be changed for the server owner or Calypsa bot.")
        try:
            actor = await guild.fetch_member(actor_id)
            target = await guild.fetch_member(target_user_id)
            bot_member = await guild.fetch_member(bot_user.id)
            current_roles = await guild.fetch_roles()
        except discord.NotFound:
            raise SchedulerError("The operator, target member or Calypsa is no longer in this server.") from None
        except discord.HTTPException:
            raise SchedulerError("Calypsa could not verify current member and role state.") from None
        role = next((item for item in current_roles if item.id == role_id), None)
        if role is None:
            raise SchedulerError("The selected Discord role no longer exists in this server.")
        if role.is_default() or role.managed:
            raise SchedulerError("The @everyone and integration-managed roles cannot be changed.")
        subject = Subject(
            guild_id=guild_id, user_id=actor_id,
            is_guild_owner=(actor_id == guild.owner_id),
        )
        async with self.database.session() as session:
            allowed = (await RBACService(session).check(subject, "roles.manage")).allowed
        if not allowed:
            raise SchedulerError("Actor no longer has Calypsa permission: roles.manage.")
        if not actor.guild_permissions.manage_roles:
            raise SchedulerError("The dashboard operator needs Discord Manage Roles permission.")
        if not bot_member.guild_permissions.manage_roles or bot_member.top_role is None:
            raise SchedulerError("Calypsa needs Discord Manage Roles permission and a manageable role position.")
        if role >= bot_member.top_role:
            raise SchedulerError("Calypsa cannot manage a role at or above its highest role.")
        if actor_id != guild.owner_id and role >= actor.top_role:
            raise SchedulerError("The selected role is at or above your highest role.")
        already_assigned = role in target.roles
        if action == "assign_member" and already_assigned:
            return target_user_id
        if action == "revoke_member" and not already_assigned:
            return target_user_id

        lock = self._discord_role_action_locks.setdefault(guild_id, asyncio.Lock())
        try:
            async with lock:
                try:
                    actor = await guild.fetch_member(actor_id)
                    target = await guild.fetch_member(target_user_id)
                    bot_member = await guild.fetch_member(bot_user.id)
                    current_roles = await guild.fetch_roles()
                except discord.NotFound:
                    raise SchedulerError("The operator, target member or Calypsa is no longer available.") from None
                except discord.HTTPException:
                    raise SchedulerError("Calypsa could not refresh current member and role state.") from None
                async with self.database.session() as session:
                    allowed = (await RBACService(session).check(subject, "roles.manage")).allowed
                if not allowed or not actor.guild_permissions.manage_roles:
                    raise SchedulerError("The operator no longer has Calypsa roles.manage and Discord Manage Roles.")
                if not bot_member.guild_permissions.manage_roles or bot_member.top_role is None:
                    raise SchedulerError("Calypsa no longer has Discord Manage Roles permission.")
                role = next((item for item in current_roles if item.id == role_id), None)
                if (
                    role is None or role.is_default() or role.managed
                    or role >= bot_member.top_role
                    or (actor_id != guild.owner_id and role >= actor.top_role)
                ):
                    raise SchedulerError("The selected role is no longer safely manageable by the operator and Calypsa.")
                if (role in target.roles) == (action == "assign_member"):
                    return target_user_id
                audit_event = (
                    "discord_member_role_assigned"
                    if action == "assign_member" else "discord_member_role_revoked"
                )
                if action == "assign_member":
                    await target.add_roles(
                        role, reason=f"Dashboard role assignment by {actor} ({actor_id}): {reason.strip()}",
                    )
                else:
                    await target.remove_roles(
                        role, reason=f"Dashboard role revocation by {actor} ({actor_id}): {reason.strip()}",
                    )
                async with self.database.session() as session:
                    session.add(AuditLogEntry(
                        guild_id=guild_id,
                        event_type=audit_event,
                        actor_id=actor_id,
                        target_id=target_user_id,
                        resource_type="discord_role",
                        resource_id=role_id,
                        details={
                            "job_id": job_id,
                            "role_name": role.name,
                            "action": "assign" if action == "assign_member" else "revoke",
                        },
                    ))
                    await session.commit()
                return target_user_id
        finally:
            # Keep the guild lock registered: queued waiters and future actions
            # must continue sharing the same lock object.
            self._discord_role_action_locks[guild_id] = lock

    async def _execute_discord_role_create(
        self, guild_id: int, payload: dict[str, object], job_id: int,
    ) -> int:
        actor_id, name, color = payload.get("actor_id"), payload.get("name"), payload.get("color", 0)
        if type(actor_id) is not int or actor_id <= 0 or not isinstance(name, str) or type(color) is not int:
            raise SchedulerError("Dashboard Discord-role creation payload is invalid.")
        name = name.strip()
        if (
            not name or len(name) > 100
            or name.casefold() in {"@everyone", "@here"}
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise SchedulerError("Discord role name must contain 1–100 printable characters.")
        if not 0 <= color <= 0xFFFFFF:
            raise SchedulerError("Discord role colour is invalid.")
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("The target server is no longer available to Calypsa.")
        bot_user = self.bot.user
        if bot_user is None:
            raise SchedulerError("Calypsa's Discord identity is not ready.")
        try:
            actor = await guild.fetch_member(actor_id)
            bot_member = await guild.fetch_member(bot_user.id)
        except discord.NotFound:
            raise SchedulerError("The dashboard operator or Calypsa is no longer in this server.") from None
        except discord.HTTPException:
            raise SchedulerError("Calypsa could not verify current role-management permissions.") from None
        subject = Subject(
            guild_id=guild_id, user_id=actor_id,
            is_guild_owner=(actor_id == guild.owner_id),
        )
        async with self.database.session() as session:
            allowed = (await RBACService(session).check(subject, "roles.manage")).allowed
        if not allowed:
            raise SchedulerError("Actor no longer has Calypsa permission: roles.manage.")
        if not actor.guild_permissions.manage_roles:
            raise SchedulerError("The dashboard operator needs Discord Manage Roles permission.")
        if not bot_member.guild_permissions.manage_roles or bot_member.top_role is None:
            raise SchedulerError("Calypsa needs Discord Manage Roles permission and a manageable role position.")
        lock = self._discord_role_action_locks.setdefault(guild_id, asyncio.Lock())
        try:
            async with lock:
                try:
                    current_roles = await guild.fetch_roles()
                except discord.HTTPException:
                    raise SchedulerError("Calypsa could not inspect the current Discord role list.") from None
                if any(role.name.casefold() == name.casefold() for role in current_roles):
                    raise SchedulerError("A Discord role with this name already exists.")
                created = await guild.create_role(
                    name=name,
                    permissions=discord.Permissions.none(),
                    colour=discord.Colour(color),
                    hoist=False,
                    mentionable=False,
                    reason=f"Dashboard Discord role creation by {actor} ({actor_id})",
                )
                async with self.database.session() as session:
                    session.add(AuditLogEntry(
                        guild_id=guild_id,
                        event_type="discord_role_created",
                        actor_id=actor_id,
                        target_id=int(created.id),
                        details={
                            "job_id": job_id,
                            "role_name": created.name,
                            "color": int(created.colour.value),
                            "permissions": 0,
                            "hoist": False,
                            "mentionable": False,
                        },
                    ))
                    await session.commit()
                return int(created.id)
        finally:
            # Keep the guild lock registered so queued waiters and future role
            # actions continue sharing one lock object across create/assign/revoke.
            self._discord_role_action_locks[guild_id] = lock

    async def _execute_role_action(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        if payload.get("action") == "create":
            return await self._execute_discord_role_create(guild_id, payload, job_id)
        if payload.get("action") in {"assign_member", "revoke_member"}:
            return await self._execute_discord_member_role_change(guild_id, payload, job_id)
        if payload.get("action") != "temporary_grant":
            raise SchedulerError("Unsupported dashboard role action.")
        actor_id, user_id, role_id, duration_seconds = (
            payload.get("actor_id"), payload.get("user_id"), payload.get("role_id"), payload.get("duration_seconds")
        )
        if not all(type(value) is int and value > 0 for value in (actor_id, user_id, role_id)):
            raise SchedulerError("Dashboard temporary-role payload is invalid.")
        if type(duration_seconds) is not int or not 60 <= duration_seconds <= 30 * 86400:
            raise SchedulerError("Temporary role duration is invalid.")
        guild = self.bot.get_guild(guild_id)
        actor = guild.get_member(actor_id) if guild else None
        member = guild.get_member(user_id) if guild else None
        role = guild.get_role(role_id) if guild else None
        if guild is None or actor is None or member is None or role is None:
            raise SchedulerError("The actor, member or role is no longer available in this server.")
        if member.bot or member.id == guild.owner_id:
            raise SchedulerError("Temporary roles cannot be assigned to bots or the server owner.")
        subject = Subject(
            guild_id=guild_id, user_id=actor_id,
            is_guild_owner=(actor_id == guild.owner_id),
        )
        async with self.database.session() as session:
            allowed = (await RBACService(session).check(subject, "roles.manage")).allowed
        if not allowed:
            raise SchedulerError("Actor no longer has Calypsa permission: roles.manage.")
        if role.is_default() or role.managed or guild.me is None or role >= guild.me.top_role:
            raise SchedulerError("Calypsa cannot safely manage the selected role.")
        if actor_id != guild.owner_id and role >= actor.top_role:
            raise SchedulerError("The selected role is at or above your highest role.")
        if not guild.me.guild_permissions.manage_roles:
            raise SchedulerError("Calypsa needs Manage Roles permission.")
        # Persist the expiry before the Discord side effect. The expiry worker
        # locks and rechecks this row before removal; writing afterward could
        # let it remove a freshly re-granted role while the extension is saved.
        async with self.database.session() as session:
            service = RoleLifecycleService(session)
            previous_expiry, previous_granted_by = await service.prepare_temporary_role_grant(
                guild_id, user_id, role_id,
            )
            if not temporary_role_grant_is_safe(
                already_has_role=(role in member.roles),
                existing_expiry=previous_expiry,
            ):
                raise SchedulerError(
                    "Member already has this role without a tracked temporary expiry; "
                    "refusing to schedule its removal."
                )
            item = await service.grant_temporary_role(
                guild_id, user_id, role_id, actor_id, timedelta(seconds=duration_seconds),
            )
        try:
            await member.add_roles(role, reason=f"Dashboard temporary role grant by {actor} ({actor_id})")
        except (discord.Forbidden, discord.HTTPException) as exc:
            if not discord_role_outcome_is_ambiguous(exc):
                expected_expiry = item.expires_at
                # SQLite strips timezone metadata from DateTime round-trips;
                # production PostgreSQL timestamps are already UTC-aware.
                if expected_expiry.utcoffset() is None:
                    expected_expiry = expected_expiry.replace(tzinfo=UTC)
                if previous_expiry is not None and previous_expiry.utcoffset() is None:
                    previous_expiry = previous_expiry.replace(tzinfo=UTC)
                async with self.database.session() as session:
                    await RoleLifecycleService(session).cancel_temporary_role_grant(
                        item.id, expected_expires_at=expected_expiry,
                        previous_expires_at=previous_expiry,
                        previous_granted_by=previous_granted_by,
                    )
            raise
        return int(item.id)

    async def _execute_structure_restore(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        actor_id, token, reason = payload.get("actor_id"), payload.get("token"), payload.get("reason")
        if type(actor_id) is not int or actor_id <= 0 or not isinstance(token, str) or not isinstance(reason, str):
            raise SchedulerError("Dashboard structure-recovery payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        actor = guild.get_member(actor_id) if guild else None
        if guild is None or actor is None:
            raise SchedulerError("The dashboard operator or server is unavailable.")
        async with self.database.session() as session:
            service = StructureRecoveryService(session)
            snapshot, _expires = await service.inspect_request(guild_id, actor_id, token)
            await service.consume_request(guild_id, actor_id, token)
            try:
                resource, warnings = await restore_structure_snapshot(guild, snapshot, reason=reason)
                await service.mark_recovered(guild_id, snapshot.id, actor_id, resource.id, warnings=warnings)
            except asyncio.CancelledError:
                # Cancellation can arrive after Discord created the resource but
                # before its ID was durably recorded. Keep the snapshot locked
                # for manual reconciliation and emit the same explicit
                # ambiguous-outcome audit event as a lost Discord response.
                await service.record_failure(
                    guild_id, snapshot.id, actor_id,
                    "Recovery worker was cancelled while the Discord outcome may be unknown.",
                    outcome_unknown=True,
                )
                raise
            except Exception as exc:
                await service.record_failure(
                    guild_id, snapshot.id, actor_id, str(exc)[:2000],
                    outcome_unknown=recovery_outcome_is_ambiguous(exc),
                )
                raise
        return int(snapshot.id)

    async def _execute_security_action(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        action, actor_id = payload.get("action"), payload.get("actor_id")
        if not isinstance(action, str) or type(actor_id) is not int:
            raise SchedulerError("Dashboard security payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        actor = guild.get_member(actor_id) if guild else None
        if guild is None or actor is None:
            raise SchedulerError("The dashboard operator or server is unavailable.")
        async with self.database.session() as session:
            service = QuarantineService(session)
            if action == "configure":
                role_id, age = payload.get("role_id"), payload.get("min_age_days")
                role = guild.get_role(role_id) if type(role_id) is int else None
                if role is None or type(age) is not int:
                    raise SchedulerError("Quarantine configuration is incomplete.")
                await service.configure(guild, actor, role, age)
            elif action == "warning_policy":
                enabled = payload.get("enabled")
                threshold = payload.get("threshold")
                window_days = payload.get("window_days")
                timeout_minutes = payload.get("timeout_minutes")
                if type(enabled) is not bool or type(threshold) is not int or type(window_days) is not int or type(timeout_minutes) is not int:
                    raise SchedulerError("Warning-policy payload is invalid.")
                await ModerationService(session).configure_warning_policy(
                    guild, actor, enabled=enabled, threshold=threshold,
                    window_days=window_days, timeout_minutes=timeout_minutes,
                )
            elif action == "mute_role":
                role_id = payload.get("role_id")
                role = guild.get_role(role_id) if type(role_id) is int else None
                if role is None:
                    raise SchedulerError("Mute role is no longer available in this server.")
                await ModerationService(session).configure_mute_role(guild, actor, role)
            elif action == "disable":
                await service.disable(guild, actor)
            elif action == "release":
                target_id = payload.get("target_user_id")
                target = guild.get_member(target_id) if type(target_id) is int else None
                if target is None:
                    raise SchedulerError("The quarantine target is no longer in the server.")
                await service.release(guild, actor, target)
            else:
                raise SchedulerError("Unsupported quarantine action.")
        return guild_id

    async def _execute_voice_test(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        channel_id = payload.get("channel_id")
        if type(channel_id) is not int or channel_id <= 0:
            raise SchedulerError("Voice-test channel ID is invalid.")
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, discord.VoiceChannel):
            raise SchedulerError("Selected channel is not a standard Discord voice channel.")
        await run_voice_loopback_test(channel)
        return channel_id

    async def _execute_poll_create(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        actor_id, channel_id = payload.get("actor_id"), payload.get("channel_id")
        question, options, duration_seconds = payload.get("question"), payload.get("options"), payload.get("duration_seconds")
        if (
            type(actor_id) is not int or actor_id <= 0
            or type(channel_id) is not int or channel_id <= 0
            or not isinstance(question, str) or not question.strip() or len(question) > 250
            or not isinstance(options, list) or not 1 <= len(options) <= 10
            or any(not isinstance(option, str) or not option.strip() or len(option) > 80 for option in options)
            or type(duration_seconds) is not int or not 60 <= duration_seconds <= 7 * 86400
        ):
            raise SchedulerError("Dashboard poll payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, discord.TextChannel):
            raise SchedulerError("Selected poll channel is not available as a text channel.")
        emoji_map = ["1️⃣","2️⃣","3️⃣","4️⃣","5️⃣","6️⃣","7️⃣","8️⃣","9️⃣","🔟"]
        description = "\n".join(f"{emoji_map[index]} {option.strip()}" for index, option in enumerate(options))
        embed = discord.Embed(title=question.strip(), description=description)
        embed.set_footer(text=f"Calypsa Poll · Job {job_id}")
        message = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        for emoji in emoji_map[:len(options)]:
            await message.add_reaction(emoji)
        async with self.database.session() as session:
            item = await CommunityService(session).create_poll(
                guild_id, channel.id, message.id, actor_id, question.strip(),
                [option.strip() for option in options], timedelta(seconds=duration_seconds),
            )
        return int(item.message_id)

    async def _execute_giveaway_create(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        actor_id, channel_id = payload.get("actor_id"), payload.get("channel_id")
        prize, winner_count, duration_seconds = payload.get("prize"), payload.get("winner_count"), payload.get("duration_seconds")
        if (
            type(actor_id) is not int or actor_id <= 0
            or type(channel_id) is not int or channel_id <= 0
            or not isinstance(prize, str) or not prize.strip() or len(prize) > 200
            or type(winner_count) is not int or not 1 <= winner_count <= 10
            or type(duration_seconds) is not int or not 60 <= duration_seconds <= 30 * 86400
        ):
            raise SchedulerError("Dashboard giveaway payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, discord.TextChannel):
            raise SchedulerError("Selected giveaway channel is not available as a text channel.")
        end_at = datetime.now(UTC) + timedelta(seconds=duration_seconds)
        embed = discord.Embed(title="🎉 Giveaway", description=f"**Prize:** {prize.strip()}\n**Winners:** {winner_count}\n**Ends:** <t:{int(end_at.timestamp())}:R>")
        embed.set_footer(text="React with 🎉 to enter.")
        message = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        await message.add_reaction("🎉")
        async with self.database.session() as session:
            item = await CommunityWorkflowService(session).create_giveaway(
                guild_id, channel.id, message.id, actor_id, prize.strip(),
                winner_count, timedelta(seconds=duration_seconds),
            )
        return int(item.message_id)

    async def _execute_ticket_close(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        actor_id, channel_id = payload.get("actor_id"), payload.get("channel_id")
        if type(actor_id) is not int or actor_id <= 0 or type(channel_id) is not int or channel_id <= 0:
            raise SchedulerError("Dashboard ticket-close payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        actor = guild.get_member(actor_id) if guild else None
        if guild is None or actor is None:
            raise SchedulerError("The dashboard operator or server is unavailable.")
        channel = guild.get_channel(channel_id)
        async with self.database.session() as session:
            service = CommunityWorkflowService(session)
            ticket = await service.ticket_for_close(channel_id)
            settings = await service.ticket_settings(guild_id)
        if ticket is None:
            raise SchedulerError("This channel is not a Calypsa ticket.")
        staff_role = guild.get_role(settings.staff_role_id) if settings and settings.staff_role_id else None
        if actor.id != ticket.opener_id and (staff_role is None or staff_role not in actor.roles) and actor.id != guild.owner_id:
            raise SchedulerError("Only the ticket opener, configured staff, or server owner can close this ticket.")

        # A previous attempt may have committed the closed state before Discord
        # accepted the channel deletion. Resume from that state without rebuilding
        # or re-posting the transcript.
        if ticket.status == "open":
            if not isinstance(channel, discord.TextChannel):
                raise SchedulerError("The open ticket channel is unavailable; the ticket remains open.")
            messages = [message async for message in channel.history(limit=200, oldest_first=False)]
            messages.reverse()
            entries: list[str] = []
            for message in messages:
                entry = [
                    f"[{message.created_at.isoformat()}] {message.author} ({message.author.id}): "
                    f"{discord.utils.escape_mentions(message.content)}"
                ]
                for attachment in getattr(message, "attachments", ()):
                    entry.append(f"  Attachment: {attachment.filename} ({attachment.size} bytes) — {attachment.url}")
                for embed in getattr(message, "embeds", ()):
                    entry.append("  Embed: " + json.dumps(embed.to_dict(), ensure_ascii=False, sort_keys=True))
                entries.append("\n".join(entry))
            transcript = "\n".join(entries)
            if settings and settings.transcript_channel_id:
                destination = guild.get_channel(settings.transcript_channel_id)
                if not isinstance(destination, discord.TextChannel):
                    raise SchedulerError("The transcript archive channel is unavailable; the ticket remains open.")
                marker = f"[Calypsa ticket transcript #{ticket.id}]"
                already_archived = False
                if self.bot.user is not None:
                    async for archived in destination.history(limit=100):
                        if archived.author.id == self.bot.user.id and marker in archived.content:
                            already_archived = True
                            break
                if not already_archived:
                    transcript_file = discord.File(
                        io.BytesIO((transcript or "No messages recorded.").encode("utf-8")),
                        filename=f"ticket-{ticket.id}-transcript.txt",
                    )
                    await destination.send(
                        f"{marker}\n**Ticket transcript · #{ticket.id}**",
                        file=transcript_file,
                    )
            async with self.database.session() as session:
                closed = await CommunityWorkflowService(session).close_ticket(ticket, actor.id, transcript)
            if not closed:
                async with self.database.session() as session:
                    ticket = await CommunityWorkflowService(session).ticket_for_close(channel_id)
                if ticket is None or ticket.status != "closed":
                    raise SchedulerError("The ticket could not be moved into the closed state.")
        elif ticket.status != "closed":
            raise SchedulerError("The ticket is not in a closable state.")

        # If Discord already deleted the channel before a timeout/connection loss,
        # the persisted closed ticket is sufficient to finish this job on retry.
        if channel is None:
            return int(ticket.id)
        if not isinstance(channel, discord.TextChannel):
            raise SchedulerError("The closed ticket channel is no longer a supported text channel.")
        try:
            await channel.delete(delay=10)
        except discord.NotFound:
            pass
        except (discord.Forbidden, discord.HTTPException) as exc:
            raise ChannelManagementError(
                "Ticket channel deletion outcome is unknown; inspect whether the channel still exists before retrying."
            ) from exc
        return int(ticket.id)

    async def _claim(self) -> list[ClaimedJob]:
        async with self.database.session() as session:
            async with session.begin():
                jobs = await SchedulerService(session).claim_due(
                    limit=self.batch_size,
                    lease_seconds=self.lease_seconds,
                )
                claimed = [
                    ClaimedJob(
                        id=job.id,
                        guild_id=job.guild_id,
                        job_type=job.job_type,
                        payload=dict(job.payload),
                        lease_token=job.lease_token or "",
                    )
                    for job in jobs
                ]
        return claimed

    async def _finish(
        self, job: ClaimedJob, *, error: Exception | None = None,
        delivered_message_id: int | None = None, delivery_unknown: bool = False,
        terminal_failure: bool = False,
    ) -> None:
        async with self.database.session() as session:
            async with session.begin():
                service = SchedulerService(session)
                if delivery_unknown and error is not None:
                    accepted = await service.mark_delivery_unknown(
                        job_id=job.id, lease_token=job.lease_token,
                        error=str(error)[:500],
                    )
                elif error is None:
                    accepted = await service.complete(
                        job_id=job.id,
                        lease_token=job.lease_token,
                        delivered_message_id=(
                            delivered_message_id if job.job_type == "send_message" else None
                        ),
                    )
                else:
                    accepted = await service.fail(
                        job_id=job.id,
                        lease_token=job.lease_token,
                        error=str(error)[:500],
                        terminal=terminal_failure,
                    )
                if not accepted:
                    log.warning(
                        "Scheduled job %s could not be finalized because its lease is no longer valid.",
                        job.id,
                    )

    async def run_once(self) -> int:
        """Claim and process one bounded batch; useful for tests and operations."""
        jobs = await self._claim()
        for job in jobs:
            handler = self.handlers.get(job.job_type)
            try:
                if handler is None:
                    raise SchedulerError("No handler is registered for this job type.")
                if job.job_type in EXTERNAL_EFFECT_JOB_TYPES:
                    async with self.database.session() as session:
                        async with session.begin():
                            started = await SchedulerService(session).mark_delivery_started(
                                job_id=job.id, lease_token=job.lease_token,
                            )
                    if not started:
                        log.warning("Scheduled external-action job %s lost its lease before execution began.", job.id)
                        continue
                delivered_message_id = await handler(job.guild_id, job.payload, job.id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error(
                    "Scheduled job %s failed with %s.",
                    job.id,
                    type(exc).__name__,
                )
                ambiguous_message = (
                    job.job_type == "send_message"
                    and not isinstance(exc, SchedulerError)
                    and not (isinstance(exc, discord.HTTPException) and 400 <= exc.status < 500)
                )
                ambiguous_moderation = (
                    job.job_type == "moderation_action"
                    and (
                        isinstance(exc, ModerationOutcomeUnknown)
                        or not isinstance(exc, (ModerationError, SchedulerError))
                    )
                )
                ambiguous_channel = (
                    job.job_type == "channel_action"
                    and (
                        not isinstance(exc, (ChannelManagementError, SchedulerError))
                        or (
                            isinstance(exc, ChannelManagementError)
                            and (
                                "partially completed" in str(exc).casefold()
                                or "outcome is unknown" in str(exc).casefold()
                            )
                        )
                    )
                )
                ambiguous_recovery = (
                    job.job_type == "structure_restore"
                    and recovery_outcome_is_ambiguous(exc)
                )
                ambiguous_external = (
                    job.job_type in {"role_action", "security_action", "voice_test", "massban_execute"}
                    and not isinstance(exc, SchedulerError)
                )
                # Polls and giveaways publish to Discord before persisting their
                # database records. Any unexpected failure after the durable
                # start marker may therefore leave a real announcement behind.
                # Keep those outcomes out of the retry queue until an operator
                # has inspected Discord; SchedulerError is reserved for their
                # preflight validation failures.
                ambiguous_community_create = (
                    job.job_type in {"community_poll_create", "community_giveaway_create"}
                    and not isinstance(exc, SchedulerError)
                )
                ambiguous_ticket_close = (
                    job.job_type == "ticket_close"
                    and not isinstance(exc, SchedulerError)
                )
                terminal_external_failure = (
                    job.job_type in {
                        "moderation_action", "channel_action", "role_action",
                        "structure_restore", "security_action", "voice_test", "massban_execute",
                    }
                    and isinstance(exc, SchedulerError)
                ) or (
                    job.job_type == "moderation_action"
                    and isinstance(exc, ModerationError)
                    and not isinstance(exc, ModerationOutcomeUnknown)
                ) or (
                    job.job_type == "channel_action"
                    and isinstance(exc, ChannelManagementError)
                    and not ambiguous_channel
                ) or (
                    job.job_type in {"community_poll_create", "community_giveaway_create"}
                    and isinstance(exc, SchedulerError)
                ) or (
                    job.job_type == "ticket_close"
                    and isinstance(exc, SchedulerError)
                )
                await self._finish(
                    job,
                    error=exc,
                    delivery_unknown=(
                        ambiguous_message or ambiguous_moderation
                        or ambiguous_channel or ambiguous_recovery or ambiguous_external
                        or ambiguous_community_create
                        or ambiguous_ticket_close
                    ),
                    terminal_failure=terminal_external_failure,
                )
            else:
                await self._finish(job, delivered_message_id=delivered_message_id)
        return len(jobs)

    async def _cleanup_terminal_jobs(self) -> int:
        """Run bounded 90-day terminal-job retention without deleting audit logs."""
        async with self.database.session() as session:
            async with session.begin():
                return await SchedulerService(session).cleanup_terminal_jobs(
                    batch_size=100,
                    retention_days=90,
                )

    async def run(self) -> None:
        """Long-running supervised polling loop; safe to cancel during shutdown."""
        await self.bot.wait_until_ready()
        log.info("Scheduled job worker started.")
        try:
            while not self._stopping.is_set() and not self.bot.is_closed():
                try:
                    loop_time = asyncio.get_running_loop().time()
                    if loop_time - self._last_retention_cleanup >= 6 * 60 * 60:
                        removed = await self._cleanup_terminal_jobs()
                        self._last_retention_cleanup = loop_time
                        if removed:
                            log.info("Scheduled-job retention removed %s old terminal jobs.", removed)
                    processed = await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.error("Scheduled job worker polling cycle failed (%s).", type(exc).__name__)
                    processed = 0
                if processed == 0:
                    try:
                        await asyncio.wait_for(
                            self._stopping.wait(),
                            timeout=self.poll_interval,
                        )
                    except TimeoutError:
                        pass
        finally:
            log.info("Scheduled job worker stopped.")

    def stop(self) -> None:
        self._stopping.set()
