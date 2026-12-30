"""Discord client and application lifecycle."""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
import io
import hashlib
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4
import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from discord import app_commands
from discord.ext import commands
from calypsa.config import Settings
from calypsa.audit_logging import AuditLogService, AuditNotificationDispatcher, DurableAuditNotificationWorker, AuditOutboxRetentionWorker
from calypsa.automod import AutoModService
from calypsa.channel_management import ChannelManagementError, ChannelManagementService, is_slowmode_channel
from calypsa.database import Database
from calypsa.command_sync import CommandSyncService, command_tree_fingerprint
from calypsa.moderation import ModerationError, ModerationService, format_moderation_failure, parse_massban_member_ids
from calypsa.massban_approvals import MassbanApprovalError, MassbanApprovalService, execute_approved_massban, execute_massban_without_approval
from calypsa.models import AutoModRule, QuarantineRecord, ReactionRole
from calypsa.prefix_commands import PrefixCommands
from calypsa.security import QuarantineService
from calypsa.structure_recovery import StructureSnapshotService
from calypsa.moderation_blacklist import ModerationBlacklistService
from calypsa.security_monitor import SECURITY_TRACKER, SecurityService, send_security_alert
from calypsa.permission_catalog import format_permission_catalog_navigation, format_permission_catalog_page, permission_autocomplete_matches
from calypsa.rbac import RBACService, RBAC_PERMISSION_CATALOG, Subject
from calypsa.role_lifecycle import (
    RoleLifecycleService, reaction_role_panel_access_lock, safe_persistent_role_ids,
)
from calypsa.role_security import has_blocked_self_assignment_permissions
from calypsa.community import CommunityService
from calypsa.community_greetings import render_greeting_template
from calypsa.community_workflows import CommunityWorkflowService
from calypsa.ticket_panels import handle_ticket_panel_component
from calypsa.command_parity import register_parity_commands
from calypsa.help_ui import HelpPaginator, slash_help_pages
from calypsa.scheduled_worker import ScheduledJobWorker
from calypsa.health import HealthAlertTracker, collect_health_snapshot, health_summary, monitor_event_loop_lag, record_command_latency, record_command_outcome
from calypsa.voice_support import run_voice_loopback_test, voice_runtime_report

log = logging.getLogger(__name__)

async def _fetch_temporary_role_member(guild: discord.Guild, user_id: int):
    """Resolve a temporary-role target even when it is absent from the member cache."""
    member = guild.get_member(user_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user_id)
    except discord.NotFound:
        # A departed member cannot still hold a role in this guild; the expiry
        # record can be safely retired by the caller.
        return None


class CalypsaBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.invites = True
        intents.members = True
        intents.message_content = True
        super().__init__(
            command_prefix=commands.when_mentioned_or(settings.command_prefix),
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False),
        )
        self.settings = settings
        self.started_at = time.monotonic()
        self.database: Database | None = None
        # Disabled AutoMod guilds are skipped without opening a DB session on every message.
        self._automod_enabled_cache: dict[int, tuple[float, bool]] = {}
        self._automod_cache_ttl = 5.0
        self._role_expiry_task: asyncio.Task | None = None
        self._reaction_role_locks: dict[tuple[int, int, int], asyncio.Lock] = {}
        self._reaction_role_lock_users: dict[tuple[int, int, int], int] = {}
        self._community_worker_task: asyncio.Task | None = None
        self._social_worker_task: asyncio.Task | None = None
        self._custom_command_cooldowns: dict[tuple[int, int, str], float] = {}
        # Fixed lock stripes bound memory while serializing each channel/message key.
        self._sticky_locks = tuple(asyncio.Lock() for _ in range(64))
        self._starboard_locks = tuple(asyncio.Lock() for _ in range(64))
        self._scheduled_worker: ScheduledJobWorker | None = None
        self._scheduled_worker_task: asyncio.Task | None = None
        self._command_started_at: dict[int, float] = {}
        self.gateway_disconnects = 0
        self.gateway_resumes = 0
        self.event_loop_lag_ms: int | str = "n/a"
        self.event_loop_lag_avg_ms: float | str = "n/a"
        self.event_loop_lag_max_ms: int | str = "n/a"
        self._event_loop_lag_task: asyncio.Task | None = None
        self._health_alert_task: asyncio.Task | None = None
        self._health_alert_tracker = HealthAlertTracker(cooldown_seconds=900)
        self._audit_notification_dispatcher = AuditNotificationDispatcher(max_queue_size=500, min_interval=1.0)
        self._audit_notification_task: asyncio.Task | None = None
        self._audit_outbox_retention_worker: AuditOutboxRetentionWorker | None = None
        self._audit_outbox_retention_task: asyncio.Task | None = None
        self._audit_reliability_alert_task: asyncio.Task | None = None

    async def setup_hook(self) -> None:
        """Initialize infrastructure before synchronizing application commands."""
        voice = voice_runtime_report()
        log.info(
            "Discord voice runtime preflight: discord.py=%s PyNaCl=%s davey=%s "
            "PyNaCl-ready=%s DAVE-ready=%s Opus-library-loaded=%s FFmpeg=%s",
            voice["discord.py"], voice["PyNaCl"], voice["davey"],
            voice["pynacl_ready"], voice["davey_ready"], voice["opus_loaded"],
            bool(voice["ffmpeg"]),
        )
        if self.settings.database_url:
            self.database = Database(
                self.settings.database_url,
                pool_size=self.settings.db_pool_size,
                max_overflow=self.settings.db_max_overflow,
                pool_timeout=self.settings.db_pool_timeout,
            )
            await self.database.check_connection()
            log.info("Database connection established.")
            self._audit_notification_dispatcher = DurableAuditNotificationWorker(
                self.database.sessions, self, min_interval=1.0
            )
            self._audit_outbox_retention_worker = AuditOutboxRetentionWorker(
                self.database.sessions,
                delivered_retention_days=self.settings.audit_outbox_delivered_retention_days,
                failed_retention_days=self.settings.audit_outbox_failed_retention_days,
                interval_seconds=self.settings.audit_outbox_cleanup_interval_seconds,
                batch_size=self.settings.audit_outbox_cleanup_batch_size,
            )
        else:
            log.warning("DATABASE_URL is not configured; persistence is disabled.")
        register_core_commands(self)
        await self.add_cog(PrefixCommands(self))

        sync_guild = None
        sync_scope = "global"
        if self.settings.dev_guild_id:
            sync_guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=sync_guild)
            sync_scope = f"guild:{self.settings.dev_guild_id}"

        fingerprint = command_tree_fingerprint(self.tree, guild=sync_guild)
        should_sync = self.settings.force_command_sync or self.database is None
        if self.database is not None and not should_sync:
            async with self.database.session() as session:
                should_sync = not await CommandSyncService(session).is_current(
                    sync_scope, fingerprint,
                )
        if not should_sync:
            log.info(
                "Application command definitions unchanged for %s; skipping Discord sync.",
                sync_scope,
            )
            return

        if sync_guild is not None:
            synced = await self.tree.sync(guild=sync_guild)
            log.info("Synchronized %d development commands.", len(synced))
        else:
            synced = await self.tree.sync()
            log.info("Synchronized %d global commands.", len(synced))

        if self.database is not None:
            async with self.database.session() as session:
                await CommandSyncService(session).record_success(sync_scope, fingerprint)

    def _start_command_timer(self, identifier: int) -> None:
        now = time.perf_counter()
        # Expire abandoned timers and cap the map if an interaction never
        # reaches a completion/error callback.
        if len(self._command_started_at) >= 1000:
            cutoff = now - 300.0
            self._command_started_at = {
                key: started for key, started in self._command_started_at.items()
                if started >= cutoff
            }
            if len(self._command_started_at) >= 2000:
                oldest = sorted(self._command_started_at, key=self._command_started_at.get)
                for key in oldest[:500]:
                    self._command_started_at.pop(key, None)
        self._command_started_at[identifier] = now

    async def on_command(self, ctx: commands.Context) -> None:
        self._start_command_timer(ctx.message.id)

    async def on_command_completion(self, ctx: commands.Context) -> None:
        record_command_outcome(self, True)
        started = self._command_started_at.pop(ctx.message.id, None)
        if started is not None:
            record_command_latency(self, (time.perf_counter() - started) * 1000, ctx.command.qualified_name if ctx.command else "unknown")

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is discord.InteractionType.application_command:
            self._start_command_timer(interaction.id)
        elif interaction.type is discord.InteractionType.component:
            if not await handle_ticket_panel_component(self, interaction):
                await self._handle_reaction_role_component(interaction)

    async def on_app_command_completion(
        self, interaction: discord.Interaction, command: app_commands.Command,
    ) -> None:
        record_command_outcome(self, True)
        started = self._command_started_at.pop(interaction.id, None)
        if started is not None:
            record_command_latency(self, (time.perf_counter() - started) * 1000, command.qualified_name)

    async def on_app_command_error(
        self, interaction: discord.Interaction, command: app_commands.Command,
        error: app_commands.AppCommandError,
    ) -> None:
        record_command_outcome(self, False)
        started = self._command_started_at.pop(interaction.id, None)
        if started is not None:
            record_command_latency(self, (time.perf_counter() - started) * 1000, command.qualified_name)

    async def on_disconnect(self) -> None:
        """Count gateway disconnect events for process-local diagnostics."""
        self.gateway_disconnects += 1
        log.warning("Discord gateway disconnected (total: %d).", self.gateway_disconnects)

    async def on_resumed(self) -> None:
        """Count successful gateway session resumptions."""
        self.gateway_resumes += 1
        log.info("Discord gateway session resumed (total: %d).", self.gateway_resumes)

    async def on_ready(self) -> None:
        if self.user is None:
            log.warning("Discord connection established without a resolved bot user.")
            return
        log.info("Logged in as %s (ID: %s).", self.user, self.user.id)
        log.info("Connected to %d guild(s).", len(self.guilds))
        if self._audit_notification_task is None or self._audit_notification_task.done():
            self._audit_notification_task = asyncio.create_task(
                self._audit_notification_dispatcher.run_supervised(), name="calypsa-audit-notification-worker"
            )
        if self.database is not None and (self._audit_reliability_alert_task is None or self._audit_reliability_alert_task.done()):
            self._audit_reliability_alert_task = asyncio.create_task(
                self._audit_reliability_alert_loop(), name="calypsa-audit-reliability-alerts"
            )
        if self._audit_outbox_retention_worker is not None and (
            self._audit_outbox_retention_task is None or self._audit_outbox_retention_task.done()
        ):
            self._audit_outbox_retention_task = asyncio.create_task(
                self._audit_outbox_retention_worker.run(), name="calypsa-audit-outbox-retention"
            )
        if self._event_loop_lag_task is None or self._event_loop_lag_task.done():
            self._event_loop_lag_task = asyncio.create_task(
                monitor_event_loop_lag(self),
                name="calypsa-event-loop-lag-monitor",
            )
        if self.settings.health_alert_owner_id is not None and (
            self._health_alert_task is None or self._health_alert_task.done()
        ):
            self._health_alert_task = asyncio.create_task(
                self._health_alert_loop(), name="calypsa-health-alerts"
            )
        if self._role_expiry_task is None or self._role_expiry_task.done():
            self._role_expiry_task = asyncio.create_task(self._temporary_role_expiry_loop())
        if self._community_worker_task is None or self._community_worker_task.done():
            self._community_worker_task = asyncio.create_task(self._community_giveaway_loop())
        if self._social_worker_task is None or self._social_worker_task.done():
            self._social_worker_task = asyncio.create_task(self._social_worker_loop(), name="calypsa-social-worker")
        if self.database is not None and (
            self._scheduled_worker_task is None or self._scheduled_worker_task.done()
        ):
            self._scheduled_worker = ScheduledJobWorker(self, self.database)
            self._scheduled_worker_task = asyncio.create_task(
                self._scheduled_worker.run(),
                name="calypsa-scheduled-job-worker",
            )
        if self.database is not None:
            for guild in self.guilds:
                try:
                    async with self.database.session() as session:
                        await RBACService(session).ensure_builtin_roles(guild.id)
                        await session.commit()
                except Exception:
                    log.exception("Could not initialize built-in Calypsa roles for guild %s.", guild.id)



    async def _health_alert_loop(self) -> None:
        """Send opt-in owner DMs only when health changes state."""
        owner_id = self.settings.health_alert_owner_id
        if owner_id is None:
            return
        while not self.is_closed():
            await asyncio.sleep(60)
            try:
                snapshot = await collect_health_snapshot(self)
                state, details = health_summary(snapshot)
                if not self._health_alert_tracker.should_notify(state):
                    continue
                owner = self.get_user(owner_id) or await self.fetch_user(owner_id)
                if state == "Degraded":
                    message = "⚠️ **Calypsa health: Degraded**\n" + details
                else:
                    message = "✅ **Calypsa health: Recovered**\nAll monitored services are operational."
                await owner.send(
                    message[:1900],
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                self._health_alert_tracker.mark_notified(state)
            except asyncio.CancelledError:
                raise
            except (discord.Forbidden, discord.NotFound):
                log.warning("Health alert DM could not be delivered to the configured owner.")
            except discord.HTTPException:
                log.warning("Discord rejected a health alert DM; it will be retried on a later health transition.")
            except Exception:
                log.exception("Health alert monitoring failed.")

    async def _audit_event(
        self,
        guild: discord.Guild | None,
        event_type: str,
        *,
        session: AsyncSession | None = None,
        **kwargs: object,
    ) -> None:
        if guild is None or self.database is None:
            return
        try:
            if session is not None:
                await AuditLogService(session).emit(
                    guild, event_type,
                    notification_dispatcher=self._audit_notification_dispatcher,
                    commit=False,
                    **kwargs,
                )
                return
            async with self.database.session() as audit_session:
                await AuditLogService(audit_session).emit(
                    guild, event_type,
                    notification_dispatcher=self._audit_notification_dispatcher,
                    **kwargs,
                )
        except Exception:
            log.exception("Could not persist audit event %s for guild %s.", event_type, guild.id)

    async def _automod_message(
        self, message: discord.Message, *, edited: bool = False
    ) -> bool:
        if message.guild is None or self.database is None:
            return False
        try:
            now = time.monotonic()
            cached = self._automod_enabled_cache.get(message.guild.id)
            if cached is not None and cached[0] > now and not cached[1]:
                return False
            async with self.database.session() as session:
                service = AutoModService(session)
                settings = await service.get_settings(message.guild.id)
                enabled = bool(settings and settings.enabled)
                self._automod_enabled_cache[message.guild.id] = (now + self._automod_cache_ttl, enabled)
                if not enabled:
                    return False
                violation = await service.enforce_message(
                    message, count_for_spam=not edited, settings=settings
                )
                return violation is not None
        except Exception:
            log.exception(
                "AutoMod processing failed for message %s in guild %s.",
                message.id, message.guild.id,
            )
            return False


    async def _security_raid_join(self, member: discord.Member) -> None:
        if self.database is None or member.bot or member.id == member.guild.owner_id:
            return
        try:
            async with self.database.session() as session:
                service = SecurityService(session)
                settings = await service.get_settings(member.guild.id)
                if settings is None or not settings.raid_enabled:
                    return
                if await service.is_allowlisted(member.guild.id, member.id):
                    return
                key = ("raid", member.guild.id)
                triggered = SECURITY_TRACKER.hit(
                    key, threshold=settings.raid_join_threshold,
                    window=settings.raid_window_seconds,
                )
                if not triggered or not SECURITY_TRACKER.alert_ready(key):
                    return
                incident, channel_id = await service.record_incident(
                    member.guild.id, "raid_join_burst", target_id=member.id,
                    details={
                        "threshold": settings.raid_join_threshold,
                        "window_seconds": settings.raid_window_seconds,
                        "detected_member_id": member.id,
                        "note": "Join burst detected; review new members and enable quarantine if needed.",
                    },
                )
            await send_security_alert(member.guild, channel_id, incident)
        except Exception:
            log.exception("Anti-raid processing failed for guild %s.", member.guild.id)

    async def _security_honeypot_message(self, message: discord.Message) -> bool:
        if message.guild is None or self.database is None or message.author.bot:
            return False
        handled = False
        try:
            async with self.database.session() as session:
                service = SecurityService(session)
                settings = await service.get_settings(message.guild.id)
                if settings is None or settings.honeypot_channel_id != message.channel.id:
                    return False
                if message.author.id == message.guild.owner_id:
                    return False
                # Once a non-owner message is confirmed to be in the honeypot,
                # fail closed if the allowlist read or later handling fails.
                handled = True
                if await service.is_allowlisted(message.guild.id, message.author.id):
                    return False
                try:
                    await message.delete()
                    action = "message_deleted"
                except discord.NotFound:
                    action = "message_already_deleted"
                except discord.Forbidden:
                    action = "delete_failed_missing_permission"
                # Continue deleting every offending message, but persist and alert at
                # most once per minute for this guild/channel to resist notification floods.
                if not SECURITY_TRACKER.alert_ready(
                    ("honeypot", message.guild.id, message.channel.id), cooldown=60,
                ):
                    return True
                incident, channel_id = await service.record_incident(
                    message.guild.id, "honeypot_triggered", actor_id=message.author.id,
                    channel_id=message.channel.id,
                    details={"action": action, "message_id": message.id},
                )
            await send_security_alert(message.guild, channel_id, incident)
            return True
        except Exception:
            log.exception("Honeypot processing failed for message %s.", message.id)
            return handled

    async def _security_audit_actor(
        self, guild: discord.Guild, action: str, target_id: int,
    ) -> int | None:
        if self.database is None or not guild.me or not guild.me.guild_permissions.view_audit_log:
            return None
        audit_action = {
            "channel_create": discord.AuditLogAction.channel_create,
            "channel_delete": discord.AuditLogAction.channel_delete,
            "channel_update": discord.AuditLogAction.channel_update,
            "role_create": discord.AuditLogAction.role_create,
            "role_delete": discord.AuditLogAction.role_delete,
            "role_update": discord.AuditLogAction.role_update,
        }.get(action)
        if audit_action is None:
            return None
        try:
            async for entry in guild.audit_logs(limit=20, action=audit_action):
                if getattr(entry.target, "id", None) == target_id:
                    age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                    if 0 <= age <= 15:
                        return entry.user.id if entry.user else None
        except (discord.Forbidden, discord.HTTPException):
            log.warning("Could not attribute Discord structure action %s in guild %s.", action, guild.id)
        except Exception:
            log.exception("Unexpected audit attribution failure for action %s in guild %s.", action, guild.id)
        return None

    async def _security_nuke_action(
        self, guild: discord.Guild, action: str, target_id: int, *, actor_id: int | None,
    ) -> None:
        if self.database is None:
            return
        if actor_id is None or actor_id == guild.owner_id or (self.user is not None and actor_id == self.user.id):
            return
        try:
            async with self.database.session() as session:
                service = SecurityService(session)
                settings = await service.get_settings(guild.id)
                if settings is None or not settings.anti_nuke_enabled:
                    return
                if await service.is_allowlisted(guild.id, actor_id):
                    return
                key = ("nuke", guild.id, actor_id, action)
                triggered = SECURITY_TRACKER.hit(
                    key, threshold=settings.nuke_action_threshold,
                    window=settings.nuke_window_seconds,
                )
                if not triggered or not SECURITY_TRACKER.alert_ready(key):
                    return
                incident, channel_id = await service.record_incident(
                    guild.id, "anti_nuke_threshold", actor_id=actor_id,
                    target_id=target_id,
                    details={
                        "action": action,
                        "threshold": settings.nuke_action_threshold,
                        "window_seconds": settings.nuke_window_seconds,
                        "response": "Alert only; no automatic punishment was applied.",
                    },
                )
            await send_security_alert(guild, channel_id, incident)
        except (discord.Forbidden, discord.HTTPException):
            log.warning("Could not inspect audit log for security action %s in guild %s.", action, guild.id)
        except Exception:
            log.exception("Anti-nuke processing failed for guild %s.", guild.id)


    async def _handle_afk_message(self, message: discord.Message) -> None:
        if self.database is None or message.guild is None or message.author.bot:
            return
        try:
            async with self.database.session() as session:
                service = CommunityService(session)
                returned = False
                if isinstance(message.author, discord.Member):
                    returned = await service.clear_afk(message.guild.id, message.author.id)
                mentioned_ids = [
                    member.id for member in message.mentions
                    if not member.bot and member.id != message.author.id
                ]
                statuses = await service.afk_for_users(message.guild.id, mentioned_ids)
            if returned:
                await message.channel.send(
                    f"Welcome back, {message.author.mention}. Your AFK status has been cleared.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            if statuses:
                notices = [
                    f"<@{item.user_id}> is AFK: **{discord.utils.escape_markdown(item.reason)}** "
                    f"({discord.utils.format_dt(item.since, style='R')})"
                    for item in statuses[:5]
                ]
                await message.reply("\n".join(notices), mention_author=False,
                                    allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("AFK status processing failed in guild %s.", message.guild.id)

    async def on_message(self, message: discord.Message) -> None:
        blocked = False
        if message.guild is not None and not message.author.bot:
            blocked = await self._security_honeypot_message(message)
            if not blocked:
                blocked = await self._automod_message(message)
        if not blocked:
            await self._handle_afk_message(message)
            if await self._handle_custom_command(message):
                blocked = True
            else:
                asyncio.create_task(self._handle_sticky_message(message), name=f"sticky-{message.id}")
                await self.process_commands(message)

    async def on_message_delete(self, message: discord.Message) -> None:
        if message.guild is None or (message.author and message.author.bot):
            return
        await self._handle_starboard_message_delete(message.guild, message.id)
        await self._audit_event(
            message.guild, "message_delete", actor_id=None,
            target_id=message.author.id if message.author else None,
            channel_id=message.channel.id,
            details={"message_id": message.id, "attachment_count": len(message.attachments),
                     "embed_count": len(message.embeds)},
        )

    async def on_bulk_message_delete(self, messages: list[discord.Message]) -> None:
        if not messages:
            return
        guild = messages[0].guild
        if guild is None:
            return
        await self._audit_event(
            guild, "message_bulk_delete", channel_id=messages[0].channel.id,
            details={"message_count": len(messages), "message_ids": [item.id for item in messages[:100]]},
        )

    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if after.guild is None or (after.author and after.author.bot):
            return
        await self._audit_event(
            after.guild, "message_edit", target_id=after.author.id if after.author else None,
            channel_id=after.channel.id,
            details={"message_id": after.id, "content_changed": before.content != after.content, "attachments_before": len(before.attachments),
                     "attachments_after": len(after.attachments), "embeds_before": len(before.embeds),
                     "embeds_after": len(after.embeds)},
        )
        if before.content != after.content:
            await self._automod_message(after, edited=True)

    async def _invite_records(self, guild: discord.Guild) -> list[dict[str, object]] | None:
        """Fetch active guild invite metadata when Manage Guild permits."""
        try:
            invites = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            log.debug("Invite usage cannot be read for guild %s; recording joins as unattributed.", guild.id)
            return None
        return [
            {
                "code": invite.code,
                "channel_id": invite.channel.id if invite.channel else None,
                "inviter_id": invite.inviter.id if invite.inviter else None,
                "uses": invite.uses or 0,
                "max_uses": invite.max_uses or 0,
                "max_age": invite.max_age or 0,
                "temporary": bool(invite.temporary),
                "created_at": invite.created_at,
            }
            for invite in invites
        ]

    async def _sync_guild_invite_snapshots(self, guild: discord.Guild) -> None:
        if self.database is None:
            return
        try:
            records = await self._invite_records(guild)
            if records is None:
                return
            async with self.database.session() as session:
                await CommunityService(session).sync_invite_snapshots(guild.id, records)
        except Exception:
            log.exception("Could not refresh invite usage snapshots for guild %s.", guild.id)

    async def _record_member_invite(self, member: discord.Member) -> None:
        if self.database is None:
            return
        try:
            records = await self._invite_records(member.guild)
            async with self.database.session() as session:
                attribution = await CommunityService(session).record_member_invite(
                    member.guild.id, member.id, records,
                    account_created_at=member.created_at,
                )
            log.info(
                "Member invite attribution recorded: guild=%s member=%s source=%s inviter=%s.",
                member.guild.id, member.id, attribution.source,
                attribution.inviter_id or "unknown",
            )
        except Exception:
            log.exception("Could not record invite attribution for member %s in guild %s.", member.id, member.guild.id)

    async def on_guild_available(self, guild: discord.Guild) -> None:
        await self._sync_guild_invite_snapshots(guild)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self._sync_guild_invite_snapshots(guild)

    async def on_member_join(self, member: discord.Member) -> None:
        await self._audit_event(member.guild, "member_join", target_id=member.id,
                                details={"account_created_at": member.created_at.isoformat()})
        # Record joins before blacklist enforcement can return early.
        await self._record_member_invite(member)
        if self.database is not None:
            try:
                async with self.database.session() as session:
                    blacklisted = await ModerationBlacklistService(session).get(member.guild.id, member.id)
                if blacklisted is not None:
                    me = member.guild.me
                    if member.id != member.guild.owner_id and me is not None and me.guild_permissions.ban_members:
                        await member.guild.ban(member, reason=f"Calypsa blacklist: {blacklisted.reason[:400]}")
                        await self._audit_event(member.guild, "moderation_blacklist_enforced",
                            actor_id=self.user.id if self.user else None, target_id=member.id,
                            details={"blacklist_entry_id": blacklisted.id})
                        log.info("Blacklisted member %s was banned on join in guild %s.", member.id, member.guild.id)
                    else:
                        log.error("Could not enforce blacklist entry for member %s in guild %s: bot lacks Ban Members or target is owner.",
                                  member.id, member.guild.id)
                    return
            except discord.HTTPException:
                log.exception("Discord rejected blacklist enforcement for member %s.", member.id)
                return
            except Exception:
                log.exception("Blacklist lookup failed for member %s in guild %s.", member.id, member.guild.id)
        quarantined = False
        quarantine_check_failed = False
        if self.database is not None:
            try:
                async with self.database.session() as session:
                    quarantined = await QuarantineService(session).quarantine_if_new(member)
                    quarantine_status = await session.scalar(
                        select(QuarantineRecord.status).where(
                            QuarantineRecord.guild_id == member.guild.id,
                            QuarantineRecord.user_id == member.id,
                        )
                    )
                    # Existing active/pending/unknown records are just as
                    # important as a newly-applied quarantine. Never restore
                    # historical roles while any of these states is present.
                    quarantined = quarantined or quarantine_status in {"active", "pending", "unknown"}
                if quarantined:
                    log.info("New member %s was quarantined by account-age policy in guild %s.",
                             member.id, member.guild.id)
            except Exception:
                quarantine_check_failed = True
                log.exception("Account-age screening failed for member %s in guild %s.",
                              member.id, member.guild.id)

        await self._security_raid_join(member)
        # Never re-apply historical roles while a quarantine decision is active
        # or its database check failed closed.
        if not quarantined and not quarantine_check_failed:
            await self._restore_persistent_roles(member)
            await self._apply_autorole(member)
            await self._apply_persisted_roles(member)
        await self._send_community_greeting(member, "welcome")

    async def _send_community_greeting(self, member: discord.Member, kind: str) -> None:
        """Deliver configured greetings without interrupting other lifecycle work."""
        if self.database is None or kind not in {"welcome", "leave", "boost"}:
            return
        try:
            async with self.database.session() as session:
                settings = await CommunityService(session).settings(member.guild.id)
            if settings is None:
                return
            if kind == "welcome" and member.bot and not settings.welcome_include_bots:
                return
            channel_id = getattr(settings, f"{kind}_channel_id", None)
            template = getattr(settings, f"{kind}_message", None)
            if channel_id and template:
                channel = member.guild.get_channel(channel_id)
                if channel is None:
                    try:
                        channel = await member.guild.fetch_channel(channel_id)
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        log.warning(
                            "Community %s channel %s is unavailable in guild %s.",
                            kind, channel_id, member.guild.id,
                        )
                        channel = None
                if isinstance(channel, discord.TextChannel) and channel.guild.id == member.guild.id:
                    try:
                        await channel.send(
                            render_greeting_template(
                                template, member, allow_member_mention=kind != "leave",
                            ),
                            allowed_mentions=(
                                discord.AllowedMentions.none()
                                if kind == "leave"
                                else discord.AllowedMentions(
                                    users=[member], roles=False, everyone=False, replied_user=False,
                                )
                            ),
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.warning("Could not send community %s message in guild %s.", kind, member.guild.id)
            if kind == "welcome" and settings.welcome_dm_message and not member.bot:
                try:
                    await member.send(
                        render_greeting_template(settings.welcome_dm_message, member),
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.info(
                        "Welcome DM could not be delivered to member %s in guild %s.",
                        member.id, member.guild.id,
                    )
        except Exception:
            log.exception(
                "Community %s greeting processing failed for member %s in guild %s.",
                kind, member.id, member.guild.id,
            )


    async def _restore_persistent_roles(self, member: discord.Member) -> None:
        """Restore safe roles only after a fail-closed, serialized quarantine check."""
        if self.database is None or member.bot or member.id == member.guild.owner_id:
            return
        try:
            async with self.database.session() as session:
                service = RoleLifecycleService(session)
                # Uses the same per-member advisory lock as QuarantineService and
                # holds it through the Discord API edit below. Recheck the durable
                # state here rather than relying only on the earlier join handler.
                if not await service.lock_persistent_role_restore(member.guild.id, member.id):
                    log.info(
                        "Persistent roles were not restored for member %s in guild %s: quarantine is active or unknown.",
                        member.id, member.guild.id,
                    )
                    return

                settings = await service.get_persistent_role_settings(member.guild.id)
                if settings is None or not settings.enabled:
                    return
                snapshot = await service.get_persistent_member_roles(member.guild.id, member.id)
                if snapshot is None:
                    return
                excluded_role_ids = await service.persistent_excluded_role_ids(
                    member.guild.id, member.id,
                )
                stored_role_ids = list(snapshot.role_ids or [])

                me = member.guild.me
                if me is None or not me.guild_permissions.manage_roles:
                    log.warning(
                        "Persistent roles could not be restored for member %s in guild %s: Manage Roles is unavailable.",
                        member.id, member.guild.id,
                    )
                    return

                existing_ids = {role.id for role in member.roles}
                candidates = [
                    role for role_id in stored_role_ids
                    if (role := member.guild.get_role(role_id)) is not None
                ]
                restorable_ids = safe_persistent_role_ids(
                    candidates, bot_top_role=me.top_role, excluded_role_ids=excluded_role_ids,
                )
                restorable_roles = [
                    role for role in candidates
                    if role.id in restorable_ids and role.id not in existing_ids
                ]
                try:
                    if restorable_roles:
                        await member.add_roles(
                            *restorable_roles,
                            reason="Calypsa persistent member roles",
                            atomic=True,
                        )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Discord rejected persistent role restoration for member %s in guild %s.",
                        member.id, member.guild.id,
                    )
                    return

                restored_ids = sorted(set(restorable_ids))
                skipped_ids = sorted(set(stored_role_ids) - set(restorable_ids))
                await service.mark_persistent_member_roles_restored(
                    member.guild.id, member.id,
                    restored_role_ids=restored_ids,
                    skipped_role_ids=skipped_ids,
                )
                if restored_ids or skipped_ids:
                    log.info(
                        "Persistent roles processed for member %s in guild %s: restored=%d skipped=%d.",
                        member.id, member.guild.id, len(restored_ids), len(skipped_ids),
                    )
        except Exception:
            log.exception(
                "Persistent role restoration failed for member %s in guild %s.",
                member.id, member.guild.id,
            )

    async def _capture_persistent_roles(self, member: discord.Member) -> None:
        """Snapshot safe, non-temporary roles as a member leaves an opted-in guild."""
        if self.database is None or member.bot or member.id == member.guild.owner_id:
            return
        try:
            async with self.database.session() as session:
                service = RoleLifecycleService(session)
                settings = await service.get_persistent_role_settings(member.guild.id)
                if settings is None or not settings.enabled:
                    return
                excluded_role_ids = await service.persistent_excluded_role_ids(member.guild.id, member.id)
                me = member.guild.me
                if me is None or not me.guild_permissions.manage_roles:
                    log.warning(
                        "Persistent roles were not captured for departing member %s in guild %s: Manage Roles is unavailable.",
                        member.id, member.guild.id,
                    )
                    return
                safe_ids = safe_persistent_role_ids(
                    member.roles,
                    bot_top_role=me.top_role,
                    excluded_role_ids=excluded_role_ids,
                )
                excluded_count = max(0, len(member.roles) - len(safe_ids))
                await service.capture_persistent_member_roles(
                    member.guild.id, member.id, safe_ids, excluded_count=excluded_count,
                )
        except Exception:
            log.exception(
                "Persistent role snapshot failed for departing member %s in guild %s.",
                member.id, member.guild.id,
            )

    async def _apply_autorole(self, member: discord.Member) -> None:
        if self.database is None or member.bot or member.id == member.guild.owner_id:
            return
        try:
            async with self.database.session() as session:
                service = RoleLifecycleService(session)
                # Autorole is an access-granting path too. Serialize it with
                # quarantine and hold the transaction through the Discord edit.
                if not await service.lock_persistent_role_restore(member.guild.id, member.id):
                    log.info(
                        "Autorole was not applied for member %s in guild %s: quarantine is active or unknown.",
                        member.id, member.guild.id,
                    )
                    return
                settings = await service.get_autorole(member.guild.id)
                if settings is None:
                    return
                role = member.guild.get_role(settings.role_id)
                me = member.guild.me
                if role is None or role.is_default() or role.managed or me is None:
                    return
                if not me.guild_permissions.manage_roles or role >= me.top_role:
                    log.warning("Configured autorole %s cannot be applied in guild %s.", settings.role_id, member.guild.id)
                    return
                await member.add_roles(role, reason="Calypsa automatic role assignment")
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not apply autorole for member %s.", member.id)
        except Exception:
            log.exception("Autorole processing failed for member %s.", member.id)

    async def _apply_persisted_roles(self, member: discord.Member) -> None:
        """Restore saved guild roles after a member rejoins, within Discord's live hierarchy."""
        if self.database is None:
            return
        me = member.guild.me
        if me is None or not me.guild_permissions.manage_roles:
            return
        try:
            async with self.database.session() as session:
                service = RoleLifecycleService(session)
                # Staff-managed mappings are a separate restore path from
                # departure snapshots, but must obey the same quarantine gate.
                # Keep the advisory-lock transaction open through Discord edits
                # so quarantine cannot race this assignment.
                if not await service.lock_persistent_role_restore(member.guild.id, member.id):
                    log.info(
                        "Staff-managed persisted roles were not restored for member %s in guild %s: quarantine is active or unknown.",
                        member.id, member.guild.id,
                    )
                    return
                assignments = await service.list_persisted_roles(
                    member.guild.id, member.id, limit=100,
                )
                current_role_ids = {role.id for role in member.roles}
                for assignment in assignments:
                    role = member.guild.get_role(assignment.role_id)
                    if (
                        role is None
                        or role.id in current_role_ids
                        or role.is_default()
                        or role.managed
                        or role >= me.top_role
                    ):
                        continue
                    try:
                        await member.add_roles(
                            role,
                            reason="Calypsa persisted role reapplication",
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.warning(
                            "Could not restore persisted role %s for member %s in guild %s.",
                            assignment.role_id, member.id, member.guild.id,
                        )
                        continue
                    current_role_ids.add(role.id)
                    await self._audit_event(
                        member.guild,
                        "persisted_role_reapplied",
                        target_id=member.id,
                        resource_type="discord_role",
                        resource_id=role.id,
                        details={"role_id": role.id},
                    )
        except Exception:
            log.exception(
                "Persisted-role restoration failed for member %s in guild %s.",
                member.id, member.guild.id,
            )

    @staticmethod
    def _social_counter_value(guild: discord.Guild, metric: str) -> int:
        members = guild.members
        if metric == "members": return int(guild.member_count or len(members))
        if metric == "humans": return sum(1 for member in members if not member.bot)
        if metric == "bots": return sum(1 for member in members if member.bot)
        if metric == "boosts": return int(guild.premium_subscription_count or 0)
        if metric == "channels": return len(guild.channels)
        if metric == "roles": return max(0, len(guild.roles) - 1)
        if metric == "online": return sum(1 for member in members if str(member.status) in {"online", "idle", "dnd"})
        return 0

    async def _refresh_social_counters_once(self) -> None:
        if self.database is None: return
        for guild in list(self.guilds):
            try:
                async with self.database.session() as session:
                    counters = await CommunityService(session).list_counters(guild.id)
                for counter in counters:
                    if not counter.enabled: continue
                    channel = guild.get_channel(counter.channel_id)
                    if channel is None or not hasattr(channel, "edit"): continue
                    channel_name = counter.label_format.replace("{metric}", counter.metric).replace("{value}", str(self._social_counter_value(guild, counter.metric)))[:100]
                    if getattr(channel, "name", None) != channel_name:
                        await channel.edit(name=channel_name, reason="Calypsa server statistics counter")
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not refresh social counters in guild %s.", guild.id)
            except Exception:
                log.exception("Social counter refresh failed in guild %s.", guild.id)

    def _prune_custom_command_cooldowns(self, *, now: float | None = None) -> int:
        """Bound process-local cooldown memory and expire entries past any valid cooldown."""
        current = time.monotonic() if now is None else now
        expired = [
            key for key, timestamp in self._custom_command_cooldowns.items()
            if current - timestamp > 7200
        ]
        for key in expired:
            self._custom_command_cooldowns.pop(key, None)
        overflow = len(self._custom_command_cooldowns) - 10000
        if overflow > 0:
            oldest = sorted(
                self._custom_command_cooldowns.items(),
                key=lambda item: item[1],
            )[:overflow]
            for key, _timestamp in oldest:
                self._custom_command_cooldowns.pop(key, None)
        return len(expired) + max(0, overflow)

    async def _social_worker_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                self._prune_custom_command_cooldowns()
                await self._refresh_social_counters_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Social worker iteration failed.")
            await asyncio.sleep(60)

    async def _handle_custom_command(self, message: discord.Message) -> bool:
        if self.database is None or message.guild is None or message.author.bot: return False
        content = message.content.strip()
        prefix = self.settings.command_prefix
        if not content.startswith(prefix): return False
        trigger = content[len(prefix):].strip().split(" ", 1)[0].casefold()
        if not trigger or trigger in self.all_commands: return False
        try:
            async with self.database.session() as session:
                command = await CommunityService(session).get_custom_command(message.guild.id, trigger)
            if command is None: return False
            now = time.monotonic(); key = (message.guild.id, message.author.id, command.trigger)
            previous = self._custom_command_cooldowns.get(key, 0.0)
            if command.cooldown_seconds and now - previous < command.cooldown_seconds: return True
            self._custom_command_cooldowns[key] = now
            rendered = CommunityService.render_template(command.response, message.author, message.guild, message.channel)
            await message.channel.send(rendered, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False, replied_user=False))
            return True
        except (discord.Forbidden, discord.HTTPException):
            return True
        except Exception:
            log.exception("Custom command processing failed in guild %s.", message.guild.id)
            return False

    async def _handle_sticky_message(self, message: discord.Message) -> None:
        if self.database is None or message.guild is None or message.author.bot: return
        lock = self._sticky_locks[message.channel.id % len(self._sticky_locks)]
        async with lock:
            try:
                async with self.database.session() as session:
                    sticky = await CommunityService(session).get_sticky(message.guild.id, message.channel.id)
                if sticky is None or not sticky.enabled or sticky.message_id == message.id: return
                now = datetime.now(UTC)
                if sticky.last_posted_at is not None and (now - sticky.last_posted_at).total_seconds() < 10:
                    return
                if sticky.message_id:
                    try:
                        old = await message.channel.fetch_message(sticky.message_id)
                        await old.delete()
                    except discord.NotFound:
                        pass
                sent = await message.channel.send(sticky.content, allowed_mentions=discord.AllowedMentions.none())
                async with self.database.session() as session:
                    current = await CommunityService(session).get_sticky(message.guild.id, message.channel.id)
                    if current is not None:
                        current.message_id = sent.id
                        current.last_posted_at = now
                        await session.commit()
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Sticky message refresh failed in channel %s.", message.channel.id)
            except Exception:
                log.exception("Sticky message processing failed in channel %s.", message.channel.id)

    async def _handle_starboard_reaction(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return
        lock_key = (payload.guild_id ^ payload.message_id) % len(self._starboard_locks)
        async with self._starboard_locks[lock_key]:
            await self._handle_starboard_reaction_locked(payload)

    async def _handle_starboard_reaction_locked(self, payload: discord.RawReactionActionEvent) -> None:
        if self.database is None or payload.guild_id is None or (self.user and payload.user_id == self.user.id): return
        guild = self.get_guild(payload.guild_id)
        if guild is None: return
        try:
            async with self.database.session() as session:
                settings = await CommunityService(session).get_starboard_settings(guild.id)
            if settings is None or not settings.enabled or settings.channel_id is None or str(payload.emoji) != settings.emoji:
                return
            if payload.channel_id == settings.channel_id: return
            channel = guild.get_channel(payload.channel_id)
            if channel is None or not hasattr(channel, "fetch_message"): return
            source = await channel.fetch_message(payload.message_id)
            if source.author.bot or source.channel.id == settings.channel_id: return
            reaction = next((item for item in source.reactions if str(item.emoji) == settings.emoji), None)
            count = int(reaction.count if reaction is not None else 0)
            async with self.database.session() as session:
                service = CommunityService(session)
                entry = await service.get_starboard_entry(guild.id, source.id)
            if count < settings.threshold:
                if entry is not None and entry.starboard_message_id:
                    star_channel = guild.get_channel(settings.channel_id)
                    if star_channel is not None:
                        try:
                            old = await star_channel.fetch_message(entry.starboard_message_id)
                            await old.delete()
                        except discord.NotFound: pass
                if entry is not None:
                    async with self.database.session() as session:
                        await CommunityService(session).remove_starboard_entry(guild.id, source.id)
                return
            star_channel = guild.get_channel(settings.channel_id)
            if star_channel is None or not hasattr(star_channel, "send"): return
            embed = discord.Embed(description=(source.content[:1900] or "*No text content*"), color=discord.Color.gold(), timestamp=source.created_at)
            embed.set_author(name=str(source.author), icon_url=source.author.display_avatar.url)
            embed.add_field(name="Source", value=f"[Jump to message]({source.jump_url}) · {count} {settings.emoji}", inline=False)
            embed.set_footer(text=f"Starboard · {source.channel.name}")
            if entry is not None and entry.starboard_message_id:
                try:
                    star_message = await star_channel.fetch_message(entry.starboard_message_id)
                    await star_message.edit(embed=embed)
                    starboard_id = star_message.id
                except discord.NotFound:
                    star_message = await star_channel.send(embed=embed)
                    starboard_id = star_message.id
            else:
                star_message = await star_channel.send(embed=embed)
                starboard_id = star_message.id
            async with self.database.session() as session:
                await CommunityService(session).upsert_starboard_entry(guild.id, source.id, source.channel.id, source.author.id, count, starboard_id)
        except (discord.Forbidden, discord.HTTPException):
            log.warning("Starboard update failed for message %s.", payload.message_id)
        except Exception:
            log.exception("Starboard processing failed for message %s.", payload.message_id)

    async def _handle_starboard_message_delete(self, guild: discord.Guild, message_id: int) -> None:
        if self.database is None: return
        try:
            async with self.database.session() as session:
                entry = await CommunityService(session).get_starboard_entry(guild.id, message_id)
            if entry is None: return
            channel = guild.get_channel((await self._starboard_channel_id(guild.id)) or 0)
            if channel is not None and entry.starboard_message_id:
                try:
                    source_message = await channel.fetch_message(entry.starboard_message_id)
                    await source_message.delete()
                except discord.NotFound: pass
            async with self.database.session() as session:
                await CommunityService(session).remove_starboard_entry(guild.id, message_id)
        except Exception: log.exception("Starboard source deletion cleanup failed for message %s.", message_id)

    async def _starboard_channel_id(self, guild_id: int) -> int | None:
        if self.database is None: return None
        async with self.database.session() as session:
            settings = await CommunityService(session).get_starboard_settings(guild_id)
        return settings.channel_id if settings and settings.enabled else None
    async def _temporary_role_expiry_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            if self.database is not None:
                try:
                    # Keyset pagination means an unprocessable early record (for example,
                    # a role above the bot's hierarchy) cannot starve later due records.
                    cursor = None
                    while True:
                        async with self.database.session() as session:
                            due = await RoleLifecycleService(session).due_temporary_roles(
                                after=cursor, limit=100,
                            )
                        if not due:
                            break
                        for record in due:
                            cursor = (record.expires_at, record.id)
                            try:
                                guild = self.get_guild(record.guild_id)
                                if guild is None:
                                    continue
                                try:
                                    member = await _fetch_temporary_role_member(guild, record.user_id)
                                except discord.HTTPException:
                                    log.exception(
                                        "Could not fetch member %s while expiring role %s; retaining the expiry record.",
                                        record.user_id, record.role_id,
                                    )
                                    continue
                                role = guild.get_role(record.role_id)
                                # Hold the expiry row lock across the Discord mutation. A concurrent
                                # timed-mute extension must wait, then create/update its own valid expiry.
                                async with self.database.session() as session:
                                    lifecycle = RoleLifecycleService(session)
                                    current = await lifecycle.lock_due_temporary_role(record.id)
                                    if current is None:
                                        continue
                                    if member is not None and role is not None:
                                        me = guild.me
                                        if me is None or not me.guild_permissions.manage_roles or role >= me.top_role:
                                            continue
                                        try:
                                            if role in member.roles:
                                                await member.remove_roles(role, reason="Calypsa temporary role expired")
                                        except (discord.Forbidden, discord.HTTPException):
                                            log.exception(
                                                "Could not expire role %s for member %s; retaining the expiry record.",
                                                record.role_id, record.user_id,
                                            )
                                            continue
                                    await lifecycle.delete_temporary_role_record(
                                        current.id, expected_expires_at=current.expires_at,
                                    )
                            except Exception:
                                # One malformed/stale record or unexpected Discord failure must
                                # not abort the remaining records in this page.
                                log.exception(
                                    "Unexpected failure processing temporary-role expiry record %s; retaining it.",
                                    record.id,
                                )
                                continue
                except Exception:
                    log.exception("Temporary role expiry worker failed.")
            await asyncio.sleep(30)


    async def _community_giveaway_loop(self) -> None:
        """Draw expired giveaways and retry their durable original-message announcement."""
        await self.wait_until_ready()
        while not self.is_closed():
            if self.database is not None:
                try:
                    cursor = None
                    while True:
                        async with self.database.session() as session:
                            due = await CommunityWorkflowService(session).due_giveaways(
                                after=cursor, limit=50,
                            )
                        if not due:
                            break
                        for giveaway in due:
                            cursor = (giveaway.ends_at, giveaway.id)
                            claim_token = uuid4().hex
                            claim_acquired = False
                            try:
                                async with self.database.session() as session:
                                    giveaway = await CommunityWorkflowService(
                                        session
                                    ).claim_giveaway_announcement(
                                        giveaway.guild_id, giveaway.id,
                                        claim_token=claim_token,
                                    )
                                if giveaway is None:
                                    # Another worker claimed this row first.
                                    continue
                                claim_acquired = True
                                last_claim_renewal = asyncio.get_running_loop().time()

                                async def renew_claim(*, force: bool = False) -> bool:
                                    nonlocal last_claim_renewal
                                    now = asyncio.get_running_loop().time()
                                    if not force and now - last_claim_renewal < 60:
                                        return True
                                    async with self.database.session() as session:
                                        renewed = await CommunityWorkflowService(
                                            session
                                        ).renew_giveaway_announcement_claim(
                                            giveaway.guild_id, giveaway.id,
                                            claim_token=claim_token,
                                        )
                                    if not renewed:
                                        log.warning(
                                            "Giveaway announcement claim %s was replaced or completed; "
                                            "worker is stopping its side effects.",
                                            giveaway.id,
                                        )
                                        return False
                                    last_claim_renewal = now
                                    return True

                                guild = self.get_guild(giveaway.guild_id)
                                channel = guild.get_channel(giveaway.channel_id) if guild else None
                                if channel is None:
                                    cached_channel = getattr(self, "get_channel", None)
                                    if callable(cached_channel):
                                        channel = cached_channel(giveaway.channel_id)
                                if channel is None:
                                    fetch_channel = getattr(self, "fetch_channel", None)
                                    if callable(fetch_channel):
                                        channel = await fetch_channel(giveaway.channel_id)
                                if not isinstance(channel, discord.TextChannel):
                                    continue
                                message = await channel.fetch_message(giveaway.message_id)
                                async with self.database.session() as session:
                                    current = await CommunityWorkflowService(session).giveaway(
                                        giveaway.guild_id, giveaway.id
                                    )
                                if current is None:
                                    continue
                                if current.ended_at is None:
                                    # Import reactions once at expiry. The normal join path closes
                                    # at ends_at, so this recovery path explicitly permits late sync.
                                    reaction = discord.utils.get(message.reactions, emoji="🎉")
                                    if reaction is not None:
                                        claim_still_owned = True
                                        async for entrant in reaction.users(limit=None):
                                            if not entrant.bot:
                                                async with self.database.session() as session:
                                                    await CommunityWorkflowService(session).join_giveaway(
                                                        giveaway.guild_id, giveaway.message_id, entrant.id,
                                                        allow_expired=True,
                                                    )
                                            if not await renew_claim():
                                                claim_still_owned = False
                                                break
                                        if not claim_still_owned:
                                            continue
                                    if not await renew_claim(force=True):
                                        continue
                                    async with self.database.session() as session:
                                        service = CommunityWorkflowService(session)
                                        current = await service.giveaway(giveaway.guild_id, giveaway.id)
                                        if current is None:
                                            continue
                                        winners = await service.draw(current)
                                else:
                                    winners = list(current.winners or [])

                                if not await renew_claim(force=True):
                                    continue

                                # Edit the original giveaway message as the single announcement
                                # surface. Replacing a named field makes retries idempotent even
                                # if Discord accepted the edit but the following DB commit failed.
                                embed = message.embeds[0] if message.embeds else discord.Embed(title="🎉 Giveaway")
                                for field_index in reversed(range(len(embed.fields))):
                                    if embed.fields[field_index].name == "Result":
                                        embed.remove_field(field_index)
                                result_text = (
                                    ", ".join(f"<@{uid}>" for uid in winners)
                                    if winners else "No valid entries."
                                )
                                embed.add_field(name="Result", value=result_text, inline=False)
                                embed.set_footer(text=f"Giveaway #{giveaway.id} · Ended")
                                await message.edit(embed=embed)
                                # The persistent claim prevents other bot replicas from
                                # racing the marker scan and sending the same winner notification.
                                result_fingerprint = hashlib.sha256(
                                    ",".join(str(uid) for uid in winners).encode("ascii")
                                ).hexdigest()[:12]
                                result_marker = f"[Calypsa giveaway result #{giveaway.id}:{result_fingerprint}]"
                                if not await renew_claim(force=True):
                                    continue
                                notification_exists = False
                                async for recent_message in channel.history(limit=100):
                                    if (
                                        self.user is not None
                                        and recent_message.author.id == self.user.id
                                        and result_marker in recent_message.content
                                    ):
                                        notification_exists = True
                                        break
                                if not notification_exists:
                                    if not await renew_claim(force=True):
                                        continue
                                    winner_mentions = (
                                        ", ".join(f"<@{uid}>" for uid in winners)
                                        if winners else "No valid entries."
                                    )
                                    await channel.send(
                                        f"{result_marker}\n🎉 Giveaway **#{giveaway.id}** results: {winner_mentions}",
                                        allowed_mentions=discord.AllowedMentions(
                                            users=True, roles=False, everyone=False,
                                        ),
                                    )
                                async with self.database.session() as session:
                                    await CommunityWorkflowService(session).mark_giveaway_announced(
                                        giveaway.guild_id, giveaway.id,
                                        expected_winners=winners, claim_token=claim_token,
                                    )
                            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                                log.exception(
                                    "Could not finish giveaway %s in guild %s; announcement remains pending.",
                                    giveaway.id, giveaway.guild_id,
                                )
                            except Exception:
                                log.exception(
                                    "Giveaway draw or announcement failed for giveaway %s; it will be retried.",
                                    giveaway.id,
                                )
                            finally:
                                if claim_acquired:
                                    try:
                                        async with self.database.session() as session:
                                            await CommunityWorkflowService(
                                                session
                                            ).release_giveaway_announcement_claim(
                                                giveaway.guild_id, giveaway.id,
                                                claim_token=claim_token,
                                            )
                                    except Exception:
                                        log.exception(
                                            "Could not release giveaway announcement claim for %s; "
                                            "it will become available after the lease expires.",
                                            giveaway.id,
                                        )
                except Exception:
                    log.exception("Community giveaway worker failed.")
            await asyncio.sleep(15)

    def _reaction_role_selection_lock(
        self, guild_id: int, message_id: int, user_id: int,
    ) -> asyncio.Lock:
        """Return the shared per-member/panel lock used by reaction and component events."""
        lock_key = (guild_id, message_id, user_id)
        return self._reaction_role_locks.setdefault(lock_key, asyncio.Lock())

    @asynccontextmanager
    async def _reaction_role_selection_guard(
        self, guild_id: int, message_id: int, user_id: int,
    ):
        """Serialize same-member selections without evicting a lock with queued waiters.

        asyncio.Lock.locked() becomes false as soon as the owner releases it,
        before a woken waiter necessarily resumes. Pruning on locked() alone can
        therefore replace a lock during that hand-off and let the same member
        acquire two different locks for one panel. Count active and waiting
        users before awaiting acquisition, then remove the entry only after the
        last holder/waiter exits (including cancellation while waiting).
        """
        lock_key = (guild_id, message_id, user_id)
        lock = self._reaction_role_selection_lock(guild_id, message_id, user_id)
        users = getattr(self, "_reaction_role_lock_users", None)
        if users is None:
            users = {}
            self._reaction_role_lock_users = users
        users[lock_key] = users.get(lock_key, 0) + 1
        try:
            async with lock:
                yield
        finally:
            remaining = users.get(lock_key, 1) - 1
            if remaining <= 0:
                users.pop(lock_key, None)
                if self._reaction_role_locks.get(lock_key) is lock:
                    self._reaction_role_locks.pop(lock_key, None)
            else:
                users[lock_key] = remaining

    async def _handle_reaction_role_component(self, interaction: discord.Interaction) -> None:
        """Handle persistent role-panel buttons and select menus without in-memory views."""
        if self.database is None or interaction.guild is None or interaction.message is None:
            return
        data = interaction.data if isinstance(interaction.data, dict) else {}
        custom_id = data.get("custom_id")
        if not isinstance(custom_id, str):
            return
        parts = custom_id.split(":")
        if len(parts) == 3 and parts[0] == "calypsa_rr_button":
            _, mode, role_text = parts
            panel_type = "buttons"
        elif len(parts) == 2 and parts[0] == "calypsa_rr_select":
            _, mode = parts
            role_text = ""
            panel_type = "select"
        else:
            return
        if mode not in {"multi", "unique"}:
            return
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            guild = interaction.guild
            message_id = interaction.message.id
            member = interaction.user
            if member.bot:
                await interaction.followup.send("Bots cannot use role-selection panels.", ephemeral=True)
                return
            if panel_type == "buttons":
                if not role_text.isascii() or not role_text.isdecimal():
                    await interaction.followup.send("That button selection is invalid.", ephemeral=True)
                    return
                requested_ids = {int(role_text)}
            else:
                raw_values = data.get("values", [])
                if not isinstance(raw_values, list) or any(not isinstance(value, str) for value in raw_values):
                    await interaction.followup.send("The selected role values are invalid.", ephemeral=True)
                    return
                if len(raw_values) != len(set(raw_values)):
                    await interaction.followup.send("Duplicate role selections are not allowed.", ephemeral=True)
                    return
                if mode == "unique" and len(raw_values) > 1:
                    await interaction.followup.send("Choose only one role in this panel.", ephemeral=True)
                    return
                if any(not value.isascii() or not value.isdecimal() for value in raw_values):
                    await interaction.followup.send("The selected role values are invalid.", ephemeral=True)
                    return
                requested_ids = {int(value) for value in raw_values}
            async with self._reaction_role_selection_guard(guild.id, message_id, member.id):
                # Keep the database panel lock until role mutation and audit complete; Dashboard deletion takes it exclusively.
                async with self.database.session() as panel_session:
                    async with reaction_role_panel_access_lock(
                        panel_session, guild.id, message_id, shared=True,
                    ):
                        # Re-read persisted panel rows after acquiring the lock. A
                        # deleted or edited panel must not accept a queued interaction.
                        prefix = f"__calypsa_{panel_type}_{mode}__:"
                        rows = list((await panel_session.scalars(
                            select(ReactionRole).where(
                                ReactionRole.guild_id == guild.id,
                                ReactionRole.channel_id == interaction.channel_id,
                                ReactionRole.message_id == message_id,
                            ).order_by(ReactionRole.id.asc()).limit(100)
                        )).all())
                        panel_rows = [row for row in rows if row.emoji.startswith(prefix)]
                        if not panel_rows or interaction.channel_id is None:
                            await interaction.followup.send("This role panel is no longer configured.", ephemeral=True)
                            return
                        configured_ids = {row.role_id for row in panel_rows}
                        if not requested_ids.issubset(configured_ids):
                            await interaction.followup.send("One or more selected roles are not part of this panel.", ephemeral=True)
                            return
                        # The queued interaction may carry a stale member snapshot.
                        # Refresh after acquiring the shared lock before evaluating a
                        # unique-mode selection against the current role set.
                        member = await guild.fetch_member(member.id)
                        if member.bot:
                            await interaction.followup.send("Bots cannot use role-selection panels.", ephemeral=True)
                            return
                        me = guild.me
                        if me is None or not me.guild_permissions.manage_roles:
                            await interaction.followup.send("Calypsa needs Manage Roles to update this selection.", ephemeral=True)
                            return
                        role_map = {role.id: role for role in guild.roles}
                        panel_roles = [role_map.get(role_id) for role_id in configured_ids]
                        if any(
                            role is None or role.is_default() or role.managed or role >= me.top_role
                            for role in panel_roles
                        ):
                            await interaction.followup.send("A role in this panel is missing or no longer manageable. Ask a server manager to update it.", ephemeral=True)
                            return
                        owned_ids = {role.id for role in member.roles}
                        if panel_type == "buttons":
                            target_id = next(iter(requested_ids))
                            if target_id in owned_ids:
                                to_add: set[int] = set()
                                to_remove = {target_id}
                            else:
                                to_add = {target_id}
                                to_remove = (configured_ids - {target_id}) & owned_ids if mode == "unique" else set()
                        else:
                            to_add = requested_ids - owned_ids
                            to_remove = (configured_ids & owned_ids) - requested_ids
                        blocked_additions = [
                            role_id for role_id in to_add
                            if has_blocked_self_assignment_permissions(role_map[role_id].permissions)
                        ]
                        if blocked_additions:
                            await interaction.followup.send(
                                "One or more selected roles now have elevated Discord permissions and cannot be self-assigned. Ask a server manager to update this panel.",
                                ephemeral=True,
                            )
                            return
                        if to_add or to_remove:
                            # Replace the complete role set in one Discord member
                            # edit. Two sequential add/remove requests could leave a
                            # unique panel half-applied if the second request failed.
                            updated_role_ids = (owned_ids | to_add) - to_remove
                            all_roles = {role.id: role for role in guild.roles}
                            all_roles.update({role.id: role for role in member.roles})
                            if not updated_role_ids.issubset(all_roles):
                                await interaction.followup.send(
                                    "A role changed while this selection was being processed. Refresh your roles and try again.",
                                    ephemeral=True,
                                )
                                return
                            await member.edit(
                                # discord.py's Member.roles includes @everyone,
                                # but Discord does not accept it in the roles PATCH.
                                roles=[
                                    all_roles[role_id]
                                    for role_id in sorted(updated_role_ids)
                                    if role_id != guild.default_role.id
                                ],
                                reason="Calypsa role-selection panel",
                            )
                        if to_add or to_remove:
                            await self._audit_event(
                                guild, "reaction_role_panel_selection",
                                session=panel_session,
                                actor_id=member.id, target_id=member.id,
                                channel_id=interaction.channel_id,
                                details={
                                    "message_id": message_id,
                                    "panel_type": panel_type,
                                    "selection_mode": mode,
                                    "roles_added": sorted(to_add),
                                    "roles_removed": sorted(to_remove),
                                },
                            )
                        if panel_type == "buttons":
                            # In unique mode, selecting a new option may also
                            # remove the previous role; the primary action is
                            # still adding/selecting the new role.
                            status = "Role removed." if target_id in owned_ids else "Role added."
                        else:
                            status = f"Selection saved: {len(requested_ids)} role(s) active."
                        await interaction.followup.send(status, ephemeral=True)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.exception("Discord rejected a role panel component interaction.")
            if interaction.response.is_done():
                await interaction.followup.send("Discord could not update your roles. Check Calypsa's role permissions and hierarchy.", ephemeral=True)
        except Exception:
            log.exception("Role panel component processing failed.")
            if interaction.response.is_done():
                await interaction.followup.send("The role panel could not be processed. Please try again or contact a server manager.", ephemeral=True)

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        await self._handle_reaction_role(payload, add=True)
        await self._handle_starboard_reaction(payload)

    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        await self._handle_reaction_role(payload, add=False)
        await self._handle_starboard_reaction(payload)

    async def _handle_reaction_role(self, payload: discord.RawReactionActionEvent, *, add: bool) -> None:
        if self.database is None or payload.guild_id is None or (self.user and payload.user_id == self.user.id):
            return
        guild = self.get_guild(payload.guild_id)
        if guild is None:
            return
        if str(payload.emoji) == "🎉":
            try:
                async with self.database.session() as session:
                    service = CommunityWorkflowService(session)
                    if add:
                        await service.join_giveaway(guild.id, payload.message_id, payload.user_id)
                    else:
                        await service.leave_giveaway(guild.id, payload.message_id, payload.user_id)
            except Exception:
                log.exception("Giveaway reaction processing failed for message %s.", payload.message_id)
        member = guild.get_member(payload.user_id)
        if member is not None and (member.bot or member.id == guild.owner_id):
            return
        try:
            async with self._reaction_role_selection_guard(
                guild.id, payload.message_id, payload.user_id,
            ):
                # Share a cross-service read lock so panel deletion cannot race this role assignment.
                async with self.database.session() as panel_session:
                    async with reaction_role_panel_access_lock(
                        panel_session, guild.id, payload.message_id, shared=True,
                    ):
                        # Re-read mappings after acquiring the lock so a queued event
                        # cannot apply a panel that was deleted while it was waiting.
                        service = RoleLifecycleService(panel_session)
                        mapping = await service.find_reaction_role(
                            guild.id, payload.message_id, str(payload.emoji)
                        )
                        rows = list((await panel_session.scalars(
                            select(ReactionRole).where(
                                ReactionRole.guild_id == guild.id,
                                ReactionRole.channel_id == payload.channel_id,
                                ReactionRole.message_id == payload.message_id,
                            ).order_by(ReactionRole.id.asc()).limit(100)
                        )).all())
                        if mapping is None or mapping.channel_id != payload.channel_id:
                            # Message IDs are globally unique, but keep the persisted
                            # channel binding authoritative for legacy/direct API mappings.
                            return
                        # Fetch inside the shared lock so concurrent reaction and
                        # component selections observe the latest server-side roles.
                        try:
                            member = await guild.fetch_member(payload.user_id)
                        except discord.NotFound:
                            return
                        except discord.HTTPException:
                            log.warning(
                                "Could not resolve reaction-role member %s in guild %s.",
                                payload.user_id, guild.id,
                            )
                            return
                        if member.bot or member.id == guild.owner_id:
                            return
                        role = guild.get_role(mapping.role_id)
                        me = guild.me
                        if (
                            role is None or role.is_default() or role.managed or me is None
                            or not me.guild_permissions.manage_roles or role >= me.top_role
                            or (add and has_blocked_self_assignment_permissions(role.permissions))
                        ):
                            return
                        current_role_ids = {item.id for item in member.roles}
                        target_role_ids = set(current_role_ids)
                        if add:
                            if mapping.emoji.startswith("__calypsa_reaction_unique__:"):
                                sibling_role_ids = {
                                    row.role_id for row in rows
                                    if row.emoji.startswith("__calypsa_reaction_unique__:")
                                    and row.role_id != mapping.role_id
                                }
                                removable_ids = {
                                    sibling_id for sibling_id in sibling_role_ids
                                    if (
                                        (sibling := guild.get_role(sibling_id)) is not None
                                        and sibling in member.roles
                                        and not sibling.is_default()
                                        and not sibling.managed
                                        and sibling < me.top_role
                                    )
                                }
                                target_role_ids.difference_update(removable_ids)
                            target_role_ids.add(role.id)
                        else:
                            target_role_ids.discard(role.id)

                        # One member PATCH avoids partially applying a unique
                        # selection through separate remove_roles/add_roles calls.
                        if target_role_ids != current_role_ids:
                            all_roles = {item.id: item for item in guild.roles}
                            all_roles.update({item.id: item for item in member.roles})
                            if not target_role_ids.issubset(all_roles):
                                log.warning(
                                    "Skipping reaction-role update for member %s: a current role is missing from the guild cache.",
                                    member.id,
                                )
                                return
                            await member.edit(
                                # Keep @everyone in the local state diff, but omit it
                                # from the explicit role list sent to Discord.
                                roles=[
                                    all_roles[role_id]
                                    for role_id in sorted(target_role_ids)
                                    if role_id != guild.default_role.id
                                ],
                                reason="Calypsa reaction role selection",
                            )
                        added_ids = sorted(target_role_ids - current_role_ids)
                        removed_ids = sorted(current_role_ids - target_role_ids)
                        if added_ids or removed_ids:
                            await self._audit_event(
                                guild, "reaction_role_panel_selection",
                                session=panel_session,
                                actor_id=member.id, target_id=member.id, channel_id=payload.channel_id,
                                details={
                                    "message_id": payload.message_id,
                                    "emoji": str(payload.emoji),
                                    "roles_added": sorted(added_ids),
                                    "roles_removed": sorted(removed_ids),
                                    "selection_mode": "unique" if mapping.emoji.startswith("__calypsa_reaction_unique__:") else "multi",
                                    "panel_type": "reaction",
                                },
                            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Reaction role operation failed for member %s.", payload.user_id)
        except Exception:
            log.exception("Reaction role handler failed for message %s.", payload.message_id)

    async def on_member_remove(self, member: discord.Member) -> None:
        await self._audit_event(member.guild, "member_leave", target_id=member.id,
                                details={"username": str(member)})
        await self._capture_persistent_roles(member)
        await self._send_community_greeting(member, "leave")

    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        old_roles = {role.id for role in before.roles}
        new_roles = {role.id for role in after.roles}
        details: dict[str, object] = {}
        if before.nick != after.nick:
            details["nickname_changed"] = True
        if old_roles != new_roles:
            details["roles_added"] = sorted(new_roles - old_roles)
            details["roles_removed"] = sorted(old_roles - new_roles)
        if details:
            await self._audit_event(after.guild, "member_update", target_id=after.id, details=details)
        if before.premium_since is None and after.premium_since is not None:
            await self._send_community_greeting(after, "boost")

    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if before.channel == after.channel and (
            before.self_mute == after.self_mute and before.self_deaf == after.self_deaf
            and before.mute == after.mute and before.deaf == after.deaf
            and before.self_stream == after.self_stream and before.self_video == after.self_video
        ):
            return
        await self._audit_event(
            member.guild, "voice_state_update", target_id=member.id,
            details={
                "channel_before": before.channel.id if before.channel else None,
                "channel_after": after.channel.id if after.channel else None,
                "self_mute": after.self_mute, "self_deaf": after.self_deaf,
                "server_mute": after.mute, "server_deaf": after.deaf,
                "streaming": after.self_stream, "video": after.self_video,
            },
        )

    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        actor_id = await self._security_audit_actor(channel.guild, "channel_create", channel.id)
        await self._audit_event(
            channel.guild, "channel_create", actor_id=actor_id, target_id=channel.id,
            resource_type="discord_channel", resource_id=channel.id,
            details={"name": channel.name, "type": str(channel.type)},
        )

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        actor_id = await self._security_audit_actor(channel.guild, "channel_delete", channel.id)
        snapshot_id = None
        if self.database is not None:
            try:
                async with self.database.session() as session:
                    snapshot = await StructureSnapshotService(session).capture_channel_delete(channel, actor_id)
                    snapshot_id = snapshot.id if snapshot is not None else None
            except Exception:
                log.exception("Could not snapshot deleted channel %s in guild %s.", channel.id, channel.guild.id)
        await self._audit_event(
            channel.guild, "channel_delete", actor_id=actor_id, target_id=channel.id,
            resource_type="discord_channel", resource_id=channel.id,
            details={"name": channel.name, "type": str(channel.type), "snapshot_id": snapshot_id},
        )
        await self._security_nuke_action(channel.guild, "channel_delete", channel.id, actor_id=actor_id)

    async def on_guild_channel_update(
        self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel
    ) -> None:
        details: dict[str, object] = {}
        if before.name != after.name:
            details["name_before"] = before.name
            details["name_after"] = after.name
        if getattr(before, "category_id", None) != getattr(after, "category_id", None):
            details["category_before"] = getattr(before, "category_id", None)
            details["category_after"] = getattr(after, "category_id", None)
        if before.overwrites != after.overwrites:
            details["permission_overwrites_changed"] = True
        if isinstance(before, discord.TextChannel) and isinstance(after, discord.TextChannel):
            if before.slowmode_delay != after.slowmode_delay:
                details["slowmode_before"] = before.slowmode_delay
                details["slowmode_after"] = after.slowmode_delay
        if details:
            actor_id = await self._security_audit_actor(after.guild, "channel_update", after.id)
            await self._audit_event(
                after.guild, "channel_update", actor_id=actor_id, target_id=after.id,
                resource_type="discord_channel", resource_id=after.id, details=details,
            )

    async def on_guild_role_create(self, role: discord.Role) -> None:
        actor_id = await self._security_audit_actor(role.guild, "role_create", role.id)
        await self._audit_event(
            role.guild, "role_create", actor_id=actor_id, target_id=role.id,
            resource_type="discord_role", resource_id=role.id,
            details={"name": role.name, "position": role.position},
        )

    async def on_guild_role_delete(self, role: discord.Role) -> None:
        actor_id = await self._security_audit_actor(role.guild, "role_delete", role.id)
        snapshot_id = None
        if self.database is not None:
            try:
                async with self.database.session() as session:
                    snapshot = await StructureSnapshotService(session).capture_role_delete(role, actor_id)
                    snapshot_id = snapshot.id if snapshot is not None else None
            except Exception:
                log.exception("Could not snapshot deleted role %s in guild %s.", role.id, role.guild.id)
        await self._audit_event(
            role.guild, "role_delete", actor_id=actor_id, target_id=role.id,
            resource_type="discord_role", resource_id=role.id,
            details={"name": role.name, "snapshot_id": snapshot_id},
        )
        await self._security_nuke_action(role.guild, "role_delete", role.id, actor_id=actor_id)

    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        details: dict[str, object] = {}
        if before.name != after.name:
            details["name_before"] = before.name
            details["name_after"] = after.name
        if before.permissions.value != after.permissions.value:
            details["permissions_before"] = before.permissions.value
            details["permissions_after"] = after.permissions.value
        if before.position != after.position:
            details["position_before"] = before.position
            details["position_after"] = after.position
        actor_id = await self._security_audit_actor(after.guild, "role_update", after.id) if details else None
        if details:
            await self._audit_event(
                after.guild, "role_update", actor_id=actor_id, target_id=after.id,
                resource_type="discord_role", resource_id=after.id, details=details,
            )
        if before.permissions.value != after.permissions.value:
            await self._security_nuke_action(after.guild, "role_update", after.id, actor_id=actor_id)

    async def on_guild_update(self, before: discord.Guild, after: discord.Guild) -> None:
        details: dict[str, object] = {}
        if before.name != after.name:
            details["name_before"] = before.name
            details["name_after"] = after.name
        if before.verification_level != after.verification_level:
            details["verification_before"] = str(before.verification_level)
            details["verification_after"] = str(after.verification_level)
        if before.explicit_content_filter != after.explicit_content_filter:
            details["content_filter_before"] = str(before.explicit_content_filter)
            details["content_filter_after"] = str(after.explicit_content_filter)
        if details:
            await self._audit_event(after, "guild_update", details=details)

    async def on_invite_create(self, invite: discord.Invite) -> None:
        if invite.guild is None:
            return
        await self._audit_event(
            invite.guild, "invite_create", actor_id=invite.inviter.id if invite.inviter else None,
            channel_id=invite.channel.id if invite.channel else None,
            details={"code": invite.code, "max_age": invite.max_age, "max_uses": invite.max_uses,
                     "temporary": invite.temporary},
        )
        await self._sync_guild_invite_snapshots(invite.guild)

    async def on_invite_delete(self, invite: discord.Invite) -> None:
        if invite.guild is None:
            return
        await self._audit_event(
            invite.guild, "invite_delete", channel_id=invite.channel.id if invite.channel else None,
            details={"code": invite.code},
        )
        if self.database is not None:
            try:
                async with self.database.session() as session:
                    await CommunityService(session).remove_invite_snapshot(invite.guild.id, invite.code)
            except Exception:
                log.exception("Could not remove deleted invite snapshot %s in guild %s.", invite.code, invite.guild.id)

    async def on_command_error(self, ctx: commands.Context[commands.Bot], error: commands.CommandError) -> None:
        record_command_outcome(self, False)
        started = self._command_started_at.pop(ctx.message.id, None)
        if started is not None:
            record_command_latency(self, (time.perf_counter() - started) * 1000, ctx.command.qualified_name if ctx.command else "unknown")
        error = getattr(error, "original", error)
        if isinstance(error, commands.CommandNotFound):
            # Unknown commands are not internal failures; keep the response quick and useful.
            await ctx.send(f"Unknown command. Use `{ctx.clean_prefix}help` to see available commands.")
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(f"Missing argument: `{error.param.name}`. Use `{ctx.clean_prefix}help {ctx.command.qualified_name if ctx.command else ''}` for usage.")
            return
        if isinstance(error, commands.BadArgument):
            await ctx.send(f"Invalid argument: {error}. Use `{ctx.clean_prefix}help {ctx.command.qualified_name if ctx.command else ''}` for usage.")
            return
        if isinstance(error, commands.NoPrivateMessage):
            await ctx.send("This command can only be used in a server.")
            return
        log.exception("Prefix command failed", exc_info=(type(error), error, error.__traceback__))
        await ctx.send("An internal error occurred. The error has been logged; please try again later.")

    async def _process_audit_reliability_alert_guild(self, guild: discord.Guild) -> None:
        """Process one guild without allowing a persistence failure to kill the worker."""
        alert = None
        delivered = False
        try:
            async with self.database.session() as session:
                alert = await AuditLogService(session).claim_reliability_alert(guild.id)
            if alert is None:
                return
            channel = guild.get_channel(alert["channel_id"])
            if channel is None:
                channel = await self.fetch_channel(alert["channel_id"])
            stats = alert["stats"]
            labels = ", ".join(x.replace("_", " ").title() for x in alert["alerts"])
            message = (
                f"⚠️ **Audit notification reliability alert**\nSignals: **{labels}**\n"
                f"Failure rate: **{stats['failure_rate_percent']:.2f}%**\n"
                "Use `audit stats` to inspect delivery health."
            )
            await channel.send(message, allowed_mentions=discord.AllowedMentions.none())
            delivered = True
        except asyncio.CancelledError:
            raise
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Could not deliver audit reliability alert for guild %s.", guild.id)
        except Exception:
            log.exception("Audit reliability alert processing failed for guild %s.", guild.id)
        finally:
            if alert is not None and self.database is not None:
                try:
                    async with self.database.session() as session:
                        await AuditLogService(session).finish_reliability_alert(
                            guild.id, delivered=delivered, expected_claimed_at=alert["claimed_at"]
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Leave the reservation fenced and let its 180-second lease expire.
                    # The next normal claim can reclaim it without stale workers overwriting it.
                    log.exception(
                        "Could not finalize audit reliability alert reservation for guild %s; "
                        "the lease will expire and be reclaimed.",
                        guild.id,
                    )

    async def _audit_reliability_alert_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            if self.database is not None:
                for guild in list(self.guilds):
                    try:
                        await self._process_audit_reliability_alert_guild(guild)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # Isolate unexpected guild-level failures; other guilds still get checked.
                        log.exception("Audit reliability alert worker failed for guild %s.", guild.id)
            await asyncio.sleep(60)

    async def close(self) -> None:
        log.info("Closing Calypsa services.")
        if self._audit_reliability_alert_task is not None:
            self._audit_reliability_alert_task.cancel()
            await asyncio.gather(self._audit_reliability_alert_task, return_exceptions=True)
            self._audit_reliability_alert_task = None
        # Stop Discord-facing background workers before disposing their shared
        # database engine; otherwise shutdown can leave tasks using a closed pool.
        for attribute in ("_role_expiry_task", "_community_worker_task", "_social_worker_task"):
            task = getattr(self, attribute, None)
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                setattr(self, attribute, None)
        if self._scheduled_worker is not None:
            self._scheduled_worker.stop()
        if self._audit_notification_task is not None:
            # Stop claiming new durable rows and let the active send finish.
            try:
                await self._audit_notification_dispatcher.drain(timeout=5.0)
            except asyncio.TimeoutError:
                pending, in_flight = self._audit_notification_dispatcher.pending, self._audit_notification_dispatcher.in_flight
                self._audit_notification_dispatcher.shutdown_drain_timeouts += 1
                self._audit_notification_dispatcher.shutdown_interrupted_in_flight += in_flight
                log.warning(
                    "Durable audit worker shutdown timed out; %d pending row(s) remain persisted and %d active delivery outcome(s) are unknown.",
                    pending, in_flight,
                )
            self._audit_notification_task.cancel()
            await asyncio.gather(self._audit_notification_task, return_exceptions=True)
            self._audit_notification_task = None
        if self._audit_outbox_retention_task is not None:
            if self._audit_outbox_retention_worker is not None:
                self._audit_outbox_retention_worker.stop()
            self._audit_outbox_retention_task.cancel()
            await asyncio.gather(self._audit_outbox_retention_task, return_exceptions=True)
            self._audit_outbox_retention_task = None
        if self._health_alert_task is not None:
            self._health_alert_task.cancel()
            await asyncio.gather(self._health_alert_task, return_exceptions=True)
            self._health_alert_task = None
        if self._event_loop_lag_task is not None:
            self._event_loop_lag_task.cancel()
            await asyncio.gather(self._event_loop_lag_task, return_exceptions=True)
            self._event_loop_lag_task = None
        if self._scheduled_worker_task is not None:
            self._scheduled_worker_task.cancel()
            await asyncio.gather(self._scheduled_worker_task, return_exceptions=True)
            self._scheduled_worker_task = None
        try:
            if self.database is not None:
                await self.database.dispose()
        finally:
            await super().close()



class MassbanConfirmView(discord.ui.View):
    """Short-lived, moderator-bound confirmation for small bulk-ban batches."""

    def __init__(
        self,
        bot: CalypsaBot,
        guild: discord.Guild,
        actor: discord.Member,
        targets: list[discord.Member],
        reason: str,
        bypass_approval: bool = False,
    ) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.guild = guild
        self.actor = actor
        self.targets = targets
        self.reason = reason
        self.bypass_approval = bypass_approval
        # A View callback can be dispatched concurrently for multiple clicks.
        # Claim the action synchronously before the first await so only one
        # callback can submit/execute the batch or race the cancel button.
        self._processing = False
        self.message: discord.WebhookMessage | None = None
        self.confirm.label = "Confirm direct massban" if bypass_approval else "Submit for staff approval"

    async def on_timeout(self) -> None:
        """Mark the ephemeral confirmation as expired instead of leaving stale buttons."""
        if self._processing:
            return
        self._processing = True
        for child in self.children:
            child.disabled = True
        self.stop()
        if self.message is None:
            return
        try:
            await self.message.edit(
                content="Massban confirmation expired. No bans were executed.",
                view=self,
            )
        except discord.HTTPException:
            log.warning("Could not update the expired massban confirmation message.")

    @discord.ui.button(label="Submit for staff approval", style=discord.ButtonStyle.danger)
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.actor.id:
            await interaction.response.send_message(
                "Only the moderator who requested this batch can submit it.", ephemeral=True
            )
            return
        if self._processing:
            await interaction.response.send_message(
                "This massban confirmation is already being processed.", ephemeral=True
            )
            return
        if self.bot.database is None:
            self._processing = True
            await interaction.response.send_message("Database is unavailable.", ephemeral=True)
            self.stop()
            return
        # There is no await between checking and setting the flag. Competing
        # confirm/cancel callbacks therefore cannot both claim this view.
        self._processing = True
        await interaction.response.defer(ephemeral=True)
        for child in self.children:
            child.disabled = True
        if self.bypass_approval:
            # RBAC may have changed while the confirmation view was open.
            # Re-check all direct-execution grants at confirmation time to prevent stale authorization.
            try:
                async with self.bot.database.session() as session:
                    subject = Subject(
                        guild_id=self.guild.id,
                        user_id=self.actor.id,
                        is_guild_owner=(self.actor.id == self.guild.owner_id),
                    )
                    rbac = RBACService(session)
                    required_permissions = (
                        "moderation.massban",
                        "moderation.massban.bypass_approval",
                        "moderation.ban",
                    )
                    decisions = await rbac.check_many(subject, required_permissions)
                missing = [
                    permission for permission in required_permissions
                    if not decisions[permission].allowed
                ]
                if missing:
                    self.stop()
                    await interaction.followup.send(
                        "Direct massban cancelled: missing Calypsa permission(s): "
                        + ", ".join(missing) + ".",
                        ephemeral=True,
                    )
                    return
                results = await execute_massban_without_approval(
                    self.bot.database, guild=self.guild, actor=self.actor,
                    targets=self.targets, reason=self.reason,
                )
            except MassbanApprovalError as exc:
                log.info("Direct massban bypass was rejected: %s", exc)
                self.stop()
                await interaction.followup.send(
                    f"Direct massban rejected: {exc}", ephemeral=True,
                )
                return
            except Exception:
                log.exception("Direct massban bypass execution failed.")
                self.stop()
                await interaction.followup.send("Direct massban failed unexpectedly; inspect audit logs and moderation cases.", ephemeral=True)
                return
            succeeded = sum(item["status"] == "completed" for item in results)
            lines = [f"• {item['target_id']}: {item['status']}" + (f" (Case #{item['case_number']})" if item.get("case_number") else f" — {item.get('message', '')}") for item in results]
            self.stop()
            await interaction.followup.send(
                f"Direct massban finished: **{succeeded}/{len(results)}** succeeded. Approval bypass was used and audited.\n" + "\n".join(lines),
                ephemeral=True,
            )
            return
        try:
            async with self.bot.database.session() as session:
                request = await MassbanApprovalService(session).create_request(
                    guild=self.guild, actor=self.actor,
                    guild_id=self.guild.id,
                    requester_id=self.actor.id,
                    target_user_ids=[target.id for target in self.targets],
                    reason=self.reason,
                )
                await session.commit()
        except MassbanApprovalError as exc:
            self.stop()
            await interaction.followup.send(
                f"Massban request rejected: {exc}", ephemeral=True
            )
            return
        except Exception:
            log.exception("Could not persist massban approval request.")
            self.stop()
            await interaction.followup.send(
                "Could not submit the massban request. No bans were executed.", ephemeral=True
            )
            return
        self.stop()
        await interaction.followup.send(
            f"Massban request **#{request.id}** submitted for independent staff approval. "
            "No bans have been executed yet.",
            ephemeral=True,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.actor.id:
            await interaction.response.send_message(
                "Only the moderator who requested this batch can cancel it.", ephemeral=True
            )
            return
        if self._processing:
            await interaction.response.send_message(
                "This massban confirmation is already being processed.", ephemeral=True
            )
            return
        self._processing = True
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content="Massban cancelled.", view=self
        )


@app_commands.command(name="massban", description="Massban up to five members; approval may be bypassed by RBAC grant.")
@app_commands.guild_only()
@app_commands.describe(
    member_ids="1–5 unique positive ASCII decimal Discord snowflake IDs, separated by commas",
    reason="Reason applied to each ban",
)
async def massban_command(
    interaction: discord.Interaction, member_ids: str, reason: str
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    try:
        ids = parse_massban_member_ids(member_ids)
    except ModerationError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > 1000:
        await interaction.response.send_message("Reason must contain 1–1000 characters.", ephemeral=True)
        return
    # Permission checks and member fetches can involve database/network I/O.
    # Defer first so a slow guild or database cannot expire the initial response.
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            subject = Subject(
                guild_id=interaction.guild.id,
                user_id=interaction.user.id,
                is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
            )
            rbac = RBACService(session)
            required_permissions = (
                "moderation.massban",
                "moderation.massban.bypass_approval",
                "moderation.ban",
            )
            decisions = await rbac.check_many(subject, required_permissions)
            if not decisions["moderation.massban"].allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.massban.", ephemeral=True
                )
                return
            bypass = decisions["moderation.massban.bypass_approval"].allowed
            if bypass and not decisions["moderation.ban"].allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.ban for direct Massban.",
                    ephemeral=True,
                )
                return
        targets: list[discord.Member] = []
        for user_id in ids:
            target = interaction.guild.get_member(user_id)
            if target is None:
                try:
                    target = await interaction.guild.fetch_member(user_id)
                except discord.NotFound:
                    await interaction.followup.send(
                        f"Member ID {user_id} is not in this server.", ephemeral=True
                    )
                    return
            targets.append(target)
    except Exception:
        log.exception("Could not prepare massban confirmation.")
        await interaction.followup.send(
            "Could not prepare the massban request.", ephemeral=True
        )
        return
    preview = "\n".join(f"• {target} (ID: {target.id})" for target in targets)
    view = MassbanConfirmView(client, interaction.guild, interaction.user, targets, clean_reason, bypass_approval=bypass)
    confirmation_message = await interaction.followup.send(
        f"**Confirm massban of {len(targets)} member(s)?**\n{preview}\n"
        f"Reason: {clean_reason}\nThis confirmation expires in 60 seconds.",
        view=view,
        ephemeral=True,
        wait=True,
    )
    view.message = confirmation_message


@app_commands.command(name="massban-cancel", description="Cancel your own pending massban request.")
@app_commands.guild_only()
@app_commands.describe(request_id="Your pending massban request number")
async def massban_cancel_command(interaction: discord.Interaction, request_id: int) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        cancelled = await MassbanApprovalService(session).cancel_request(
            guild=interaction.guild, actor=interaction.user,
            guild_id=interaction.guild.id, request_id=request_id,
            requester_id=interaction.user.id,
        )
        if cancelled:
            await session.commit()
    await interaction.followup.send(
        f"Massban request **#{request_id}** cancelled." if cancelled
        else "Request not found, no longer pending, or it belongs to another requester.",
        ephemeral=True,
    )


@app_commands.command(name="massban-requests", description="List massban requests awaiting independent staff review.")
@app_commands.guild_only()
async def massban_requests_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        subject = Subject(
            guild_id=interaction.guild.id, user_id=interaction.user.id,
            is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
        )
        if not (await RBACService(session).check(subject, "moderation.massban.approve")).allowed:
            await interaction.followup.send(
                "Missing Calypsa permission: moderation.massban.approve.", ephemeral=True
            )
            return
        requests = await MassbanApprovalService(session).list_pending(guild=interaction.guild, actor=interaction.user, guild_id=interaction.guild.id, limit=5)
        await session.commit()
    if not requests:
        await interaction.followup.send("There are no massban requests awaiting approval.", ephemeral=True)
        return
    lines = [
        f"**#{item.id}** · requester ID `{item.requester_id}` · "
        f"targets: {', '.join(str(target_id) for target_id in item.target_user_ids)} · "
        f"expires {discord.utils.format_dt(item.expires_at, style='R')}\n"
        f"Reason: {discord.utils.escape_mentions(discord.utils.escape_markdown(item.reason[:120]))}"
        for item in requests
    ]
    await interaction.followup.send(
        "**Pending massban approvals**\n" + "\n".join(lines), ephemeral=True
    )


@app_commands.command(name="massban-inspect", description="Inspect a massban request and its per-target state.")
@app_commands.guild_only()
@app_commands.describe(request_id="Massban request number")
async def massban_inspect_command(interaction: discord.Interaction, request_id: int) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        request = await MassbanApprovalService(session).get_request(
            guild=interaction.guild, actor=interaction.user,
            guild_id=interaction.guild.id, request_id=request_id,
        )
        if request is not None and request.requester_id != interaction.user.id:
            subject = Subject(
                guild_id=interaction.guild.id, user_id=interaction.user.id,
                is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
            )
            if not (await RBACService(session).check(subject, "moderation.massban.approve")).allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.massban.approve.", ephemeral=True
                )
                return
    if request is None:
        await interaction.followup.send("Massban request not found in this server.", ephemeral=True)
        return
    result_lines = [
        f"• `{item.get('target_id')}` — {item.get('status')}"
        + (f" · Case #{item.get('case_number')}" if item.get("case_number") else "")
        + (f" · {discord.utils.escape_mentions(str(item.get('message', ''))[:100])}" if item.get("message") else "")
        for item in (request.results or [])
    ]
    body = (
        f"**Massban request #{request.id}**\n"
        f"Status: **{request.status}**\n"
        f"Requester ID: `{request.requester_id}` · Reviewer ID: `{request.reviewer_id or '—'}`\n"
        f"Targets: {', '.join(str(item) for item in request.target_user_ids)}\n"
        f"Reason: {discord.utils.escape_mentions(discord.utils.escape_markdown(request.reason[:300]))}\n"
        f"Expires: {discord.utils.format_dt(request.expires_at, style='R')}\n"
        + ("**Per-target results**\n" + "\n".join(result_lines) if result_lines else "No target execution has started.")
    )
    await interaction.followup.send(body, ephemeral=True)


@app_commands.command(name="massban-review", description="Approve or reject a massban request as a second staff member.")
@app_commands.guild_only()
@app_commands.choices(decision=[
    app_commands.Choice(name="Approve and execute", value="approve"),
    app_commands.Choice(name="Reject", value="reject"),
])
@app_commands.describe(request_id="Pending massban request number", decision="Review decision", note="Optional review note")
async def massban_review_command(
    interaction: discord.Interaction, request_id: int,
    decision: app_commands.Choice[str], note: str = "",
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    approve = decision.value == "approve"
    if approve:
        if not interaction.user.guild_permissions.ban_members:
            await interaction.followup.send("You need Discord Ban Members permission to approve and execute.", ephemeral=True)
            return
        if interaction.guild.me is None or not interaction.guild.me.guild_permissions.ban_members:
            await interaction.followup.send("Calypsa is missing Discord Ban Members permission.", ephemeral=True)
            return
    try:
        async with client.database.session() as session:
            subject = Subject(
                guild_id=interaction.guild.id, user_id=interaction.user.id,
                is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
            )
            if not (await RBACService(session).check(subject, "moderation.massban.approve")).allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.massban.approve.", ephemeral=True
                )
                return
            if approve and not (await RBACService(session).check(subject, "moderation.ban")).allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.ban.", ephemeral=True
                )
                return
            reviewed = await MassbanApprovalService(session).review_request(
                guild=interaction.guild, actor=interaction.user,
                guild_id=interaction.guild.id, request_id=request_id,
                reviewer_id=interaction.user.id, approve=approve, note=note,
            )
            await session.commit()
    except MassbanApprovalError as exc:
        await interaction.followup.send(f"Massban review rejected: {exc}", ephemeral=True)
        return
    if not reviewed:
        existing = None
        if approve:
            async with client.database.session() as session:
                existing = await MassbanApprovalService(session).get_request(
                    guild=interaction.guild, actor=interaction.user,
                    guild_id=interaction.guild.id, request_id=request_id,
                )
        if existing is None or existing.status != "approved" or existing.reviewer_id != interaction.user.id:
            await interaction.followup.send(
                "Request not found, expired, already reviewed, or you are its requester. "
                "Only the reviewer who already approved it may resume an unclaimed approval.",
                ephemeral=True,
            )
            return
    if not approve and reviewed:
        await interaction.followup.send(f"Massban request **#{request_id}** rejected.", ephemeral=True)
        return
    outcome = await execute_approved_massban(
        client.database, guild=interaction.guild,
        reviewer=interaction.user, request_id=request_id,
    )
    if outcome is None:
        await interaction.followup.send(
            "The request was approved but could not be claimed for execution. Inspect its state.",
            ephemeral=True,
        )
        return
    status, results = outcome
    summary = "\n".join(
        f"• `{item['target_id']}` — {item['status']}"
        + (f" · Case #{item['case_number']}" if item.get("case_number") else "")
        for item in results
    )
    await interaction.followup.send(
        f"Massban request **#{request_id}** finished with status **{status}**.\n{summary}",
        ephemeral=True,
    )






@app_commands.command(name="purge", description="Delete up to 100 recent messages from a channel.")
@app_commands.guild_only()
@app_commands.describe(amount="Number of messages to inspect and delete", channel="Channel to clean")
async def purge_command(
    interaction: discord.Interaction,
    amount: app_commands.Range[int, 1, 100],
    channel: discord.TextChannel | None = None,
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    target_channel = channel or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await interaction.response.send_message("Choose a text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            deleted = await ChannelManagementService(session).purge(
                target_channel, interaction.user, amount
            )
        await interaction.followup.send(
            f"Deleted **{deleted}** message(s) in {target_channel.mention}.",
            ephemeral=True,
        )
    except ChannelManagementError as exc:
        await interaction.followup.send(f"Purge blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Purge command failed.")
        await interaction.followup.send("Could not purge messages.", ephemeral=True)


@app_commands.command(name="lock", description="Lock a text channel and save its original permissions.")
@app_commands.guild_only()
async def lock_command(
    interaction: discord.Interaction, channel: discord.TextChannel | None = None
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    target = channel or interaction.channel
    if not isinstance(target, discord.TextChannel):
        await interaction.response.send_message("Choose a text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            await ChannelManagementService(session).lock(target, interaction.user)
        await interaction.followup.send(
            f"Locked {target.mention}. Original @everyone permissions were saved for /unlock.",
            ephemeral=True,
        )
    except ChannelManagementError as exc:
        await interaction.followup.send(f"Lock blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Channel lock command failed.")
        await interaction.followup.send("Could not lock the channel.", ephemeral=True)


@app_commands.command(name="unlock", description="Restore the saved permissions of a Calypsa-locked channel.")
@app_commands.guild_only()
async def unlock_command(
    interaction: discord.Interaction, channel: discord.TextChannel | None = None
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    target = channel or interaction.channel
    if not isinstance(target, discord.TextChannel):
        await interaction.response.send_message("Choose a text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            await ChannelManagementService(session).unlock(target, interaction.user)
        await interaction.followup.send(
            f"Restored the saved @everyone permissions for {target.mention}.",
            ephemeral=True,
        )
    except ChannelManagementError as exc:
        await interaction.followup.send(f"Unlock blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Channel unlock command failed.")
        await interaction.followup.send("Could not unlock the channel.", ephemeral=True)


@app_commands.command(name="slowmode", description="Set a channel's slowmode in seconds.")
@app_commands.guild_only()
@app_commands.describe(seconds="0 disables slowmode; maximum 21600 seconds", channel="Target text channel")
async def slowmode_command(
    interaction: discord.Interaction,
    seconds: app_commands.Range[int, 0, 21600],
    channel: discord.TextChannel | None = None,
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    target = channel or interaction.channel
    if not isinstance(target, discord.TextChannel):
        await interaction.response.send_message("Choose a text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            await ChannelManagementService(session).slowmode(target, interaction.user, seconds)
        value = "disabled" if seconds == 0 else f"set to {seconds} second(s)"
        await interaction.followup.send(
            f"Slowmode {value} in {target.mention}.", ephemeral=True
        )
    except ChannelManagementError as exc:
        await interaction.followup.send(f"Slowmode blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Slowmode command failed.")
        await interaction.followup.send("Could not update slowmode.", ephemeral=True)



@app_commands.command(name="unlock-all", description="Restore saved permissions for every Calypsa-locked server channel.")
@app_commands.guild_only()
async def unlock_all_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    actor = interaction.user
    subject = Subject(
        guild_id=interaction.guild.id,
        user_id=actor.id,
        is_guild_owner=(actor.id == interaction.guild.owner_id),
    )
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            if not (await RBACService(session).check(subject, "channels.lockdown")).allowed:
                await interaction.followup.send("Missing Calypsa permission: channels.lockdown.", ephemeral=True)
                return
            restored, failures = await ChannelManagementService(session).unlock_all(interaction.guild, actor)
        message = (
            f"**Full-server lockdown disabled**\n"
            f"Restored: {restored}\n"
            f"Failed/skipped: {len(failures)}"
        )
        if failures:
            message += "\n" + "\n".join(failures[:10])
            if len(failures) > 10:
                message += f"\n…and {len(failures) - 10} more."
        await interaction.followup.send(message, ephemeral=True)
    except Exception:
        log.exception("Full-server unlock failed.")
        await interaction.followup.send("Could not complete the full-server unlock.", ephemeral=True)


@app_commands.command(name="panic", description="Immediately lock every server channel using standard lockdown safeguards.")
@app_commands.guild_only()
async def panic_command(interaction: discord.Interaction) -> None:
    """Emergency alias for a full-server lockdown, retaining all safeguards."""
    await lockdown_command.callback(interaction)


@app_commands.command(
    name="lockdown",
    description="Immediately run full lockdown, global slowmode, or disable; no confirmation prompt.",
)
@app_commands.guild_only()
@app_commands.describe(
    mode="full locks all channels; slow applies global slowmode; disable restores saved locks and slowmode.",
    seconds="Slowmode seconds (0 restores pre-lockdown values); defaults to 5 when mode is slow",
)
async def lockdown_command(
    interaction: discord.Interaction,
    mode: Literal["full", "slow", "disable"] = "full",
    seconds: app_commands.Range[int, 0, 21600] | None = None,
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    actor = interaction.user
    if mode != "slow" and seconds is not None:
        await interaction.response.send_message(
            "The seconds option is only valid when mode is slow.", ephemeral=True
        )
        return
    await interaction.response.defer(ephemeral=True)

    subject = Subject(
        guild_id=interaction.guild.id,
        user_id=actor.id,
        is_guild_owner=(actor.id == interaction.guild.owner_id),
    )

    if mode == "slow":
        duration = 5 if seconds is None else seconds
        try:
            async with client.database.session() as session:
                decision = await RBACService(session).check(subject, "channels.lockdown")
                if not decision.allowed:
                    await interaction.followup.send(
                        "Missing Calypsa permission: channels.lockdown.", ephemeral=True
                    )
                    return
            targets = [
                channel for channel in interaction.guild.channels
                if is_slowmode_channel(channel)
            ]
            if not targets:
                await interaction.followup.send(
                    "No message-capable channels are available for slowmode.", ephemeral=True
                )
                return
            semaphore = asyncio.Semaphore(5)

            async def update_channel(channel: discord.abc.GuildChannel) -> tuple[bool, str | None]:
                async with semaphore:
                    try:
                        async with client.database.session() as session:
                            changed = await ChannelManagementService(session).lockdown_slowmode(
                                channel, actor, duration,
                            )
                        if duration == 0 and not changed:
                            return False, f"#{channel.name}: no saved global slowmode backup; channel left unchanged"
                        return True, None
                    except ChannelManagementError as exc:
                        return False, f"#{channel.name}: {exc}"
                    except Exception:
                        log.exception(
                            "Slash server-wide slowmode update failed for channel %s (%s).",
                            channel.name, channel.id,
                        )
                        return False, f"#{channel.name}: unexpected error"

            outcomes = await asyncio.gather(*(update_channel(channel) for channel in targets))
            updated = sum(1 for success, _ in outcomes if success)
            failures = [failure for _, failure in outcomes if failure is not None]
            action = "restored pre-lockdown values" if duration == 0 else f"set to {duration}s"
            message = (
                f"Server-wide slowmode {action}.\n"
                f"Updated: {updated}/{len(targets)} message-capable channels.\n"
                f"Failed/skipped: {len(failures)}"
            )
            if failures:
                message += "\n" + "\n".join(failures[:10])
                if len(failures) > 10:
                    message += f"\n…and {len(failures) - 10} more."
            await interaction.followup.send(message, ephemeral=True)
        except Exception:
            log.exception("Could not execute global slowmode.")
            await interaction.followup.send(
                "Could not complete the global slowmode update.", ephemeral=True
            )
        return

    if mode == "disable":
        try:
            async with client.database.session() as session:
                decision = await RBACService(session).check(subject, "channels.lockdown")
                if not decision.allowed:
                    await interaction.followup.send(
                        "Missing Calypsa permission: channels.lockdown.", ephemeral=True
                    )
                    return
                service = ChannelManagementService(session)
                restored, lock_failures = await service.unlock_all(
                    interaction.guild, actor, allow_lockdown=True,
                )
                slowmode_restored, slowmode_failures = await service.restore_lockdown_slowmodes(
                    interaction.guild, actor, allow_lockdown=True,
                )
            failures = [*lock_failures, *slowmode_failures]
            message = (
                "✅ **Full-server lockdown successfully disabled.**\n"
                f"Channel locks restored: {restored}\n"
                f"Slowmode settings restored: {slowmode_restored}\n"
                f"Failed/skipped: {len(failures)}"
            )
            if failures:
                message += "\n" + "\n".join(failures[:10])
                if len(failures) > 10:
                    message += f"\n…and {len(failures) - 10} more."
            await interaction.followup.send(message, ephemeral=True)
        except Exception:
            log.exception("Full-server unlock failed.")
            await interaction.followup.send(
                "Could not complete the full-server unlock.", ephemeral=True
            )
        return

    try:
        async with client.database.session() as session:
            rbac = RBACService(session)
            decision = await rbac.check(subject, "channels.lockdown")
            if not decision.allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: channels.lockdown.", ephemeral=True
                )
                return
        channels = list(interaction.guild.channels)
        if not channels:
            await interaction.followup.send(
                "No server channels were found.", ephemeral=True
            )
            return
        locked_count = 0
        failures: list[str] = []
        for channel in channels:
            try:
                async with client.database.session() as session:
                    await ChannelManagementService(session).lock(
                        channel, actor, allow_lockdown=True,
                    )
                locked_count += 1
            except ChannelManagementError as exc:
                failures.append(f"{channel.name}: {exc}")
            except Exception:
                log.exception("Slash lockdown failed for channel ID %s.", channel.id)
                failures.append(f"{channel.name}: unexpected internal error")
        if failures:
            await interaction.followup.send(
                f"Full-server lockdown partially completed: {locked_count}/{len(channels)} channels locked; {len(failures)} failed.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            "✅ Full-server lockdown successful.", ephemeral=True
        )
    except Exception:
        log.exception("Could not authorize lockdown request.")
        await interaction.followup.send(
            "Could not authorize lockdown.", ephemeral=True
        )


@app_commands.command(name="permissions", description="Show effective Calypsa permissions for yourself or a member.")
@app_commands.guild_only()
@app_commands.describe(member="Optional member whose effective permissions you want to inspect")
async def permissions_command(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    target = member or interaction.user
    subject = Subject(guild_id=interaction.guild.id, user_id=target.id, is_guild_owner=(target.id == interaction.guild.owner_id))
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            service = RBACService(session)
            decision_map = await service.check_many(subject, RBAC_PERMISSION_CATALOG)
            decisions = [(key, decision_map[key]) for key in RBAC_PERMISSION_CATALOG]
        granted = [(key, decision) for key, decision in decisions if decision.allowed]
        denied = [(key, decision) for key, decision in decisions if not decision.allowed]
        lines = [f"Effective Calypsa permissions for {target.mention}", f"Granted: {len(granted)} · Not granted: {len(denied)}"]
        lines.extend(f"YES {key}" + (f" · via {decision.matched_by}" if decision.matched_by else "") for key, decision in granted)
        lines.extend(f"NO  {key}" for key, decision in denied)
        content = "\n".join(lines)
        for offset in range(0, len(content), 1900):
            await interaction.followup.send(content[offset:offset + 1900], ephemeral=True)
    except Exception:
        log.exception("Could not inspect effective Calypsa permissions.")
        await interaction.followup.send("Could not load effective permissions.", ephemeral=True)

role_group = app_commands.Group(name="role", description="Manage Calypsa's internal permission roles.")


def _role_actor(interaction: discord.Interaction) -> tuple[CalypsaBot, discord.Member, Subject] | None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return None
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        return None
    actor = interaction.user
    return client, actor, Subject(
        guild_id=interaction.guild.id,
        user_id=actor.id,
        is_guild_owner=(actor.id == interaction.guild.owner_id),
    )


@role_group.command(name="list", description="List this server's Calypsa roles.")
@app_commands.guild_only()
async def role_list_command(interaction: discord.Interaction) -> None:
    context = _role_actor(interaction)
    if context is None:
        await interaction.response.send_message(
            "This command requires a server and an available database.", ephemeral=True
        )
        return
    client, _, _ = context
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            roles = await RBACService(session).list_roles(interaction.guild.id)
        if not roles:
            await interaction.followup.send(
                "No managed roles exist yet. A server owner can create one with /role create.",
                ephemeral=True,
            )
            return
        lines = [
            f"**{role.name}** · ID: `{role.id}` · Priority: {role.priority}"
            + (" · Built-in" if role.is_system else "")
            for role in roles[:25]
        ]
        await interaction.followup.send("\n".join(lines), ephemeral=True)
    except Exception:
        log.exception("Could not list managed roles.")
        await interaction.followup.send("Could not load managed roles.", ephemeral=True)


@role_group.command(name="create", description="Create a Calypsa permission role.")
@app_commands.guild_only()
@app_commands.describe(name="Unique role name", priority="Priority below your own highest role")
async def role_create_command(
    interaction: discord.Interaction, name: str, priority: app_commands.Range[int, 0, 1000]
) -> None:
    context = _role_actor(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            role = await RBACService(session).create_role(
                interaction.guild.id, name, priority, subject
            )
            await session.commit()
        await interaction.followup.send(
            f"Created Calypsa role **{role.name}** (ID: `{role.id}`, priority {role.priority}).",
            ephemeral=True,
        )
    except (ValueError, PermissionError) as exc:
        await interaction.followup.send(f"Role creation blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Could not create managed role.")
        await interaction.followup.send("Could not create the role.", ephemeral=True)


@role_group.command(name="delete", description="Delete a non-system Calypsa role.")
@app_commands.guild_only()
async def role_delete_command(interaction: discord.Interaction, role_id: int) -> None:
    context = _role_actor(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            await RBACService(session).delete_role(interaction.guild.id, role_id, subject)
            await session.commit()
        await interaction.followup.send(f"Deleted managed role ID `{role_id}`.", ephemeral=True)
    except (ValueError, PermissionError) as exc:
        await interaction.followup.send(f"Role deletion blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Could not delete managed role.")
        await interaction.followup.send("Could not delete the role.", ephemeral=True)


@role_group.command(name="assign", description="Assign a Calypsa role to a server member.")
@app_commands.guild_only()
@app_commands.describe(member="Member receiving the role", role_id="Calypsa role ID", expires_hours="Optional expiry in hours")
async def role_assign_command(
    interaction: discord.Interaction,
    member: discord.Member,
    role_id: int,
    expires_hours: app_commands.Range[int, 1, 8760] | None = None,
) -> None:
    context = _role_actor(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    if member.id == actor.id and actor.id != interaction.guild.owner_id:
        await interaction.response.send_message("You cannot assign a role to yourself.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            service = RBACService(session)
            await service.ensure_builtin_roles(interaction.guild.id)
            expires_at = datetime.now(UTC) + timedelta(hours=expires_hours) if expires_hours else None
            await service.assign_role(interaction.guild.id, member.id, role_id, subject, expires_at)
            await session.commit()
        suffix = f" for {expires_hours} hour(s)" if expires_hours else ""
        await interaction.followup.send(
            f"Assigned Calypsa role ID `{role_id}` to {member.mention}{suffix}.",
            ephemeral=True,
        )
    except (ValueError, PermissionError) as exc:
        await interaction.followup.send(f"Role assignment blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Could not assign managed role.")
        await interaction.followup.send("Could not assign the role.", ephemeral=True)


@role_group.command(name="revoke", description="Revoke a Calypsa role from a server member.")
@app_commands.guild_only()
async def role_revoke_command(
    interaction: discord.Interaction, member: discord.Member, role_id: int
) -> None:
    context = _role_actor(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            await RBACService(session).revoke_role(
                interaction.guild.id, member.id, role_id, subject
            )
            await session.commit()
        await interaction.followup.send(
            f"Revoked Calypsa role ID `{role_id}` from {member.mention}.",
            ephemeral=True,
        )
    except (ValueError, PermissionError) as exc:
        await interaction.followup.send(f"Role revocation blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Could not revoke managed role.")
        await interaction.followup.send("Could not revoke the role.", ephemeral=True)


@role_group.command(name="permission", description="Grant or remove a permission from a Calypsa role.")
@app_commands.guild_only()
@app_commands.describe(role_id="Calypsa role ID", permission="Search permissions (25 suggestions max); browse all 40 via /permission-catalog", enabled="True to grant, false to remove")

async def role_permission_command(
    interaction: discord.Interaction, role_id: int, permission: str, enabled: bool
) -> None:
    context = _role_actor(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            await RBACService(session).set_role_permission(
                role_id, permission, enabled, subject
            )
            await session.commit()
        verb = "Granted" if enabled else "Removed"
        await interaction.followup.send(
            f"{verb} `{permission}` on Calypsa role ID `{role_id}`.",
            ephemeral=True,
        )
    except (ValueError, PermissionError) as exc:
        await interaction.followup.send(f"Permission update blocked: {exc}", ephemeral=True)
    except Exception:
        log.exception("Could not update managed role permission.")
        await interaction.followup.send("Could not update the role permission.", ephemeral=True)


@role_permission_command.autocomplete("permission")
async def role_permission_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    """Search the full RBAC catalog; Discord permits at most 25 choices per response."""
    matches = permission_autocomplete_matches(RBAC_PERMISSION_CATALOG, current, limit=25)
    return [app_commands.Choice(name=key, value=key) for key in matches]


async def _moderation_command(
    interaction: discord.Interaction,
    target: discord.Member,
    action: str,
    reason: str,
    duration: timedelta | None = None,
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message(
            "Database is unavailable; moderation actions are disabled.", ephemeral=True
        )
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            case = await ModerationService(session).execute(
                interaction.guild, interaction.user, target, action, reason, duration=duration
            )
    except ModerationError as exc:
        await interaction.followup.send(
            format_moderation_failure(exc, fallback="Moderation blocked"),
            ephemeral=True,
        )
        return
    except Exception:
        log.exception("Moderation command failed unexpectedly.")
        await interaction.followup.send(
            "An internal error occurred. Check the bot logs and moderation case state.",
            ephemeral=True,
        )
        return
    await interaction.followup.send(
        f"Case **#{case.case_number}** recorded: **{action}** for {target.mention}. "
        f"Status: **{case.status}**. Reason: {reason}",
        ephemeral=True,
    )


@app_commands.command(name="warn", description="Record a warning for a server member.")
@app_commands.guild_only()
@app_commands.describe(member="Member to warn", reason="Reason for the warning")
async def warn_command(
    interaction: discord.Interaction, member: discord.Member, reason: str
) -> None:
    await _moderation_command(interaction, member, "warn", reason)


@app_commands.command(name="timeout", description="Temporarily prevent a member from chatting.")
@app_commands.guild_only()
@app_commands.describe(
    member="Member to timeout", duration_minutes="Duration from 1 to 40320 minutes",
    reason="Reason for the timeout",
)
async def timeout_command(
    interaction: discord.Interaction,
    member: discord.Member,
    duration_minutes: app_commands.Range[int, 1, 40320],
    reason: str,
) -> None:
    await _moderation_command(
        interaction, member, "timeout", reason, timedelta(minutes=duration_minutes)
    )



@app_commands.command(name="mute", description="Mute a member using Discord's timeout feature.")
@app_commands.guild_only()
@app_commands.describe(
    member="Member to mute", duration_minutes="Duration from 1 to 40320 minutes",
    reason="Reason for the mute",
)
async def mute_command(
    interaction: discord.Interaction,
    member: discord.Member,
    duration_minutes: app_commands.Range[int, 1, 40320],
    reason: str,
) -> None:
    await _moderation_command(
        interaction, member, "timeout", reason, timedelta(minutes=duration_minutes)
    )


@app_commands.command(name="kick", description="Remove a member from this server.")
@app_commands.guild_only()
@app_commands.describe(member="Member to kick", reason="Reason for the kick")
async def kick_command(
    interaction: discord.Interaction, member: discord.Member, reason: str
) -> None:
    await _moderation_command(interaction, member, "kick", reason)


@app_commands.command(name="ban", description="Ban a member from this server.")
@app_commands.guild_only()
@app_commands.describe(member="Member to ban", reason="Reason for the ban")
async def ban_command(
    interaction: discord.Interaction, member: discord.Member, reason: str
) -> None:
    await _moderation_command(interaction, member, "ban", reason)


@app_commands.command(name="softban", description="Ban and immediately unban a member.")
@app_commands.guild_only()
@app_commands.describe(member="Member to softban", reason="Reason for the softban")
async def softban_command(
    interaction: discord.Interaction, member: discord.Member, reason: str
) -> None:
    await _moderation_command(interaction, member, "softban", reason)


@app_commands.command(name="case", description="View recent moderation cases.")
@app_commands.guild_only()
@app_commands.describe(member="Optionally filter cases by member")
async def case_command(
    interaction: discord.Interaction, member: discord.Member | None = None
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            subject = Subject(
                guild_id=interaction.guild.id,
                user_id=interaction.user.id,
                is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
            )
            decision = await RBACService(session).check(subject, "moderation.case.view")
            if not decision.allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.case.view.", ephemeral=True
                )
                return
            cases = await ModerationService(session).get_cases(
                interaction.guild.id, target_user_id=member.id if member else None, limit=15
            )
    except Exception:
        log.exception("Case history command failed.")
        await interaction.followup.send("Could not load case history.", ephemeral=True)
        return
    if not cases:
        await interaction.followup.send("No moderation cases found.", ephemeral=True)
        return
    lines = [
        f"**#{item.case_number}** · {item.action} · <@{item.target_user_id}> · "
        f"{item.status} · {item.reason[:120]}"
        for item in cases
    ]
    await interaction.followup.send("\n".join(lines), ephemeral=True)



@app_commands.command(name="modstats", description="View moderation statistics for server staff.")
@app_commands.guild_only()
@app_commands.describe(member="Optionally view one staff member")
async def modstats_command(
    interaction: discord.Interaction, member: discord.Member | None = None
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with client.database.session() as session:
            subject = Subject(
                guild_id=interaction.guild.id,
                user_id=interaction.user.id,
                is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
            )
            decision = await RBACService(session).check(subject, "moderation.case.view")
            if not decision.allowed:
                await interaction.followup.send(
                    "Missing Calypsa permission: moderation.case.view.", ephemeral=True
                )
                return
            stats = await ModerationService(session).get_staff_stats(
                interaction.guild.id,
                moderator_user_id=member.id if member else None,
            )
    except Exception:
        log.exception("Moderation statistics command failed.")
        await interaction.followup.send("Could not load moderation statistics.", ephemeral=True)
        return
    if not stats:
        await interaction.followup.send("No completed moderation actions found.", ephemeral=True)
        return
    lines = [
        f"<@{moderator_id}> · **{action}**: {count} · "
        f"Latest: {discord.utils.format_dt(latest, style='R')}"
        for moderator_id, action, count, latest in stats[:20]
    ]
    await interaction.followup.send(
        "**Moderation statistics**\n" + "\n".join(lines), ephemeral=True
    )


@app_commands.command(name="ping", description="Check whether Calypsa is responsive.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(interaction.client.latency * 1000)
    await interaction.response.send_message(f"Pong! Gateway latency: **{latency_ms} ms**", ephemeral=True)



@app_commands.command(
    name="voice-test",
    description="Join your current voice channel, play a short test tone, and disconnect.",
)
@app_commands.guild_only()
async def voice_test_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    state = interaction.user.voice
    if state is None or not isinstance(state.channel, discord.VoiceChannel):
        await interaction.response.send_message(
            "Join a standard voice channel first, then run this command again.", ephemeral=True
        )
        return
    subject = Subject(
        guild_id=interaction.guild.id,
        user_id=interaction.user.id,
        is_guild_owner=interaction.user.id == interaction.guild.owner_id,
    )
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        allowed = (await RBACService(session).check(subject, "voice.test")).allowed
    if not allowed:
        await interaction.followup.send("Missing Calypsa permission: voice.test.", ephemeral=True)
        return
    try:
        result = await run_voice_loopback_test(state.channel)
    except (RuntimeError, discord.Forbidden, discord.HTTPException, asyncio.TimeoutError) as exc:
        await interaction.followup.send(f"Voice test failed: {str(exc)[:700]}", ephemeral=True)
        return
    except Exception:
        log.exception("Unexpected voice test failure in guild %s.", interaction.guild.id)
        await interaction.followup.send("Voice test failed unexpectedly; inspect the worker logs.", ephemeral=True)
        return
    await interaction.followup.send(result, ephemeral=True)


@app_commands.command(name="status", description="Show Calypsa runtime and service health.")
@app_commands.guild_only()
async def status_command(interaction: discord.Interaction) -> None:
    if not isinstance(interaction.user, discord.Member) or interaction.guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        await interaction.response.send_message("Database is unavailable.", ephemeral=True)
        return
    subject = Subject(
        guild_id=interaction.guild.id,
        user_id=interaction.user.id,
        is_guild_owner=interaction.user.id == interaction.guild.owner_id,
    )
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        allowed = (await RBACService(session).check(subject, "logs.view")).allowed
    if not allowed:
        await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
        return
    snapshot = await collect_health_snapshot(client)
    state, details = health_summary(snapshot)
    embed = discord.Embed(
        title=f"Calypsa Status · {state}",
        description=details,
        color=discord.Color.green() if state == "Operational" else discord.Color.orange(),
    )
    await interaction.followup.send(embed=embed, ephemeral=True)


@app_commands.command(name="help", description="Show all Calypsa slash commands with interactive pages.")
async def help_command(interaction: discord.Interaction) -> None:
    """Display every registered slash command, including nested subcommands."""
    tree = interaction.client.tree
    prefix = interaction.client.settings.command_prefix
    pages = slash_help_pages(tree, prefix)
    view = HelpPaginator(pages, interaction.user.id)
    await interaction.response.send_message(embed=pages[0], view=view, ephemeral=True)
    try:
        view.message = await interaction.original_response()
    except (discord.HTTPException, discord.NotFound):
        pass



audit_group = app_commands.Group(name="audit", description="View and configure persistent server audit logs.")


def _audit_context(interaction: discord.Interaction) -> tuple[CalypsaBot, discord.Member, Subject] | None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return None
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        return None
    actor = interaction.user
    return client, actor, Subject(
        guild_id=interaction.guild.id, user_id=actor.id,
        is_guild_owner=(actor.id == interaction.guild.owner_id),
    )




@audit_group.command(name="status", description="Show audit logging configuration.")
@app_commands.guild_only()
async def audit_status_command(interaction: discord.Interaction) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
            return
        audit_service = AuditLogService(session)
        settings = await audit_service.get_settings(interaction.guild.id)
        reservation = audit_service.reliability_alert_reservation_diagnostics(settings)
    if settings is None or settings.log_channel_id is None or not settings.enabled:
        destination = "Discord notifications disabled"
    else:
        destination = f"Notifications: <#{settings.log_channel_id}>"
    alert_enabled = bool(settings and settings.reliability_alerts_enabled)
    cooldown = int(settings.reliability_alert_cooldown_seconds) if settings else 900
    alert_state = settings.reliability_alert_status if settings else "idle"
    retention_days = int(settings.audit_history_retention_days) if settings else 365
    history_retention = "disabled" if retention_days == 0 else f"{retention_days} days"
    last_sent = (
        discord.utils.format_dt(settings.reliability_alert_sent_at, style="R")
        if settings and settings.reliability_alert_sent_at else "never"
    )
    reservation_state = str(reservation["state"])
    reservation_age = f"{reservation['age_seconds']}s" if reservation["age_seconds"] is not None else "n/a"
    await interaction.followup.send(
        "Audit history is stored in the database. "
        f"{destination}. History retention: **{history_retention}**.\n"
        f"Automatic reliability alerts: **{'Enabled' if alert_enabled else 'Disabled'}** "
        f"· cooldown **{cooldown}s** · delivery state **{alert_state}** · reservation **{reservation_state}**"
        f" · lease age **{reservation_age} / {reservation['lease_seconds']}s** · last sent **{last_sent}**.",
        ephemeral=True,
    )


@audit_group.command(name="channel", description="Set the channel for audit notifications.")
@app_commands.guild_only()
@app_commands.describe(channel="A text channel where audit notifications will be posted")
async def audit_channel_command(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    if not channel.permissions_for(interaction.guild.me).send_messages:
        await interaction.response.send_message("Calypsa cannot send messages in that channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.manage")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.manage.", ephemeral=True)
            return
        await AuditLogService(session).set_log_channel(interaction.guild.id, channel.id, actor.id)
    await interaction.followup.send(f"Audit notifications enabled in {channel.mention}.", ephemeral=True)


@audit_group.command(name="disable", description="Disable Discord audit notifications without deleting history.")
@app_commands.guild_only()
async def audit_disable_command(interaction: discord.Interaction) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.manage")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.manage.", ephemeral=True)
            return
        await AuditLogService(session).disable_notifications(interaction.guild.id, actor.id)
    await interaction.followup.send("Discord audit notifications disabled. Database history is retained.", ephemeral=True)


@audit_group.command(name="recent", description="View recent server audit events.")
@app_commands.guild_only()
@app_commands.describe(limit="Number of events to show (1–25)")
async def audit_recent_command(
    interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 15
) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
            return
        entries = await AuditLogService(session).recent(interaction.guild.id, limit)
    if not entries:
        await interaction.followup.send("No audit events recorded yet.", ephemeral=True)
        return
    lines = []
    for entry in entries:
        actor = f"<@{entry.actor_id}>" if entry.actor_id else "Unknown/system"
        target = f" · target <@{entry.target_id}>" if entry.target_id else ""
        channel = f" · channel <#{entry.channel_id}>" if entry.channel_id else ""
        stamp = discord.utils.format_dt(entry.created_at, style="R") if entry.created_at else "unknown time"
        lines.append(f"**#{entry.id} {entry.event_type}** · {actor}{target}{channel} · {stamp}")
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@audit_group.command(name="case", description="View audit events linked to one moderation case.")
@app_commands.guild_only()
@app_commands.describe(case_number="Guild-scoped moderation case number", limit="Number of linked events to show (1–25)")
async def audit_case_command(
    interaction: discord.Interaction,
    case_number: app_commands.Range[int, 1, 2147483647],
    limit: app_commands.Range[int, 1, 25] = 15,
) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
            return
        entries = await AuditLogService(session).recent_for_case(interaction.guild.id, case_number, limit)
    if not entries:
        await interaction.followup.send(
            f"No audit events are linked to moderation case #{case_number} in this server.",
            ephemeral=True,
        )
        return
    lines = [f"**Audit events for moderation case #{case_number}**"]
    for entry in entries:
        actor = f"<@{entry.actor_id}>" if entry.actor_id else "Unknown/system"
        target = f" · target <@{entry.target_id}>" if entry.target_id else ""
        channel = f" · channel <#{entry.channel_id}>" if entry.channel_id else ""
        stamp = discord.utils.format_dt(entry.created_at, style="R") if entry.created_at else "unknown time"
        lines.append(f"**#{entry.id} {entry.event_type}** · {actor}{target}{channel} · {stamp}")
    await interaction.followup.send("\n".join(lines)[:1900], ephemeral=True)


@audit_group.command(name="resource", description="View audit events linked to a Discord channel or role.")
@app_commands.guild_only()
@app_commands.choices(resource_type=[
    app_commands.Choice(name="Discord channel", value="discord_channel"),
    app_commands.Choice(name="Discord role", value="discord_role"),
])
@app_commands.describe(resource_type="Resource category", resource_id="Discord channel or role ID", limit="Number of linked events to show (1–25)")
async def audit_resource_command(
    interaction: discord.Interaction,
    resource_type: app_commands.Choice[str],
    resource_id: str,
    limit: app_commands.Range[int, 1, 25] = 15,
) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    if not resource_id.isdigit() or int(resource_id) <= 0:
        await interaction.response.send_message("Resource ID must be a positive numeric Discord ID.", ephemeral=True)
        return
    resource_id_value = int(resource_id)
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
            return
        entries = await AuditLogService(session).recent_for_resource(
            interaction.guild.id, resource_type.value, resource_id_value, limit,
        )
    if not entries:
        await interaction.followup.send(
            f"No audit events are linked to {resource_type.value} {resource_id_value} in this server.",
            ephemeral=True,
        )
        return
    lines = [f"**Audit events for {resource_type.value} {resource_id_value}**"]
    for entry in entries:
        actor = f"<@{entry.actor_id}>" if entry.actor_id else "Unknown/system"
        target = f" · target <@{entry.target_id}>" if entry.target_id else ""
        channel = f" · channel <#{entry.channel_id}>" if entry.channel_id else ""
        stamp = discord.utils.format_dt(entry.created_at, style="R") if entry.created_at else "unknown time"
        lines.append(f"**#{entry.id} {entry.event_type}** · {actor}{target}{channel} · {stamp}")
    await interaction.followup.send("\n".join(lines)[:1900], ephemeral=True)


@audit_group.command(name="export", description="Export a bounded metadata-only audit history CSV.")
@app_commands.guild_only()
@app_commands.describe(days="History window in days (1–90)", limit="Maximum rows to export (1–1,000)")
async def audit_export_command(
    interaction: discord.Interaction,
    days: app_commands.Range[int, 1, 90] = 30,
    limit: app_commands.Range[int, 1, 1000] = 1000,
) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
            return
        payload, count, truncated = await AuditLogService(session).export_csv(
            interaction.guild.id, days=days, limit=limit,
        )
    if count == 0:
        await interaction.followup.send("No audit events were found in that time window.", ephemeral=True)
        return
    filename = f"calypsa-audit-{interaction.guild.id}-{datetime.now(UTC):%Y%m%d}.csv"
    note = f"Exported {count} audit events from the last {days} days."
    if truncated:
        note += " The requested row limit was reached; increase the limit or narrow the date window."
    await interaction.followup.send(
        note, file=discord.File(io.BytesIO(payload), filename=filename), ephemeral=True,
    )


@audit_group.command(name="failed", description="List failed audit notifications eligible for manual recovery.")
@app_commands.guild_only()
@app_commands.describe(limit="Number of failed notifications to show (1–25)")
async def audit_failed_command(interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 10) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True)
            return
        rows = await AuditLogService(session).failed_notifications(interaction.guild.id, limit)
    if not rows:
        await interaction.followup.send("No failed audit notifications are eligible for recovery.", ephemeral=True)
        return
    lines = []
    for row in rows:
        stamp = discord.utils.format_dt(row.created_at, style="R") if row.created_at else "unknown time"
        lines.append(f"**Outbox #{row.id}** · channel <#{row.channel_id}> · failure: `{row.last_failure_category or 'unknown'}` · attempts: {row.attempts} · {stamp}")
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@audit_group.command(name="retry", description="Manually requeue one failed audit notification.")
@app_commands.guild_only()
@app_commands.describe(outbox_id="Outbox ID shown by /audit failed")
async def audit_retry_command(interaction: discord.Interaction, outbox_id: app_commands.Range[int, 1, 2147483647]) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.manage")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.manage.", ephemeral=True)
            return
        result = await AuditLogService(session).retry_failed_notification(interaction.guild.id, outbox_id, actor.id)
    if result is None:
        await interaction.followup.send("That outbox item is not failed, is already claimed, or does not belong to this server.", ephemeral=True)
        return
    await interaction.followup.send(
        f"Audit notification **#{outbox_id}** was requeued. Previous failure: `{result['previous_failure'] or 'unknown'}`. The action was recorded in audit history.",
        ephemeral=True,
    )


@audit_group.command(name="inspect", description="Inspect delivery diagnostics and attempt history for one audit notification.")
@app_commands.guild_only()
@app_commands.describe(outbox_id="Outbox ID to inspect")
async def audit_inspect_command(interaction: discord.Interaction, outbox_id: app_commands.Range[int, 1, 2147483647]) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True); return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True); return
        detail = await AuditLogService(session).notification_diagnostics(interaction.guild.id, outbox_id)
    if detail is None:
        await interaction.followup.send("No audit notification with that ID exists in this server.", ephemeral=True); return
    lines = [f"**Outbox #{detail['outbox_id']}** · channel <#{detail['channel_id']}>",
             f"Status: **{detail['status']}** · attempts: **{detail['attempts']}**",
             f"Last failure: `{detail['failure_category'] or 'none'}`",
             f"Created: {discord.utils.format_dt(detail['created_at'], style='R')}",
             "**Attempt history (newest first):**"]
    if detail["available_at"] is not None:
        lines.insert(4, f"Next eligible: {discord.utils.format_dt(detail['available_at'], style='R')}")
    if detail["delivered_at"] is not None:
        lines.insert(4, f"Delivered: {discord.utils.format_dt(detail['delivered_at'], style='R')}")
    for attempt in detail["history"]:
        finished = discord.utils.format_dt(attempt.finished_at, style="R") if attempt.finished_at else "in progress"
        retry = f" · retry delay {attempt.retry_delay_seconds:.2f}s" if attempt.retry_delay_seconds is not None else ""
        lines.append(f"#{attempt.id} · attempt {attempt.attempt_number} · **{attempt.outcome}** · {attempt.failure_category or 'no error'} · {finished}{retry}")
    await interaction.followup.send("\n".join(lines)[:1900], ephemeral=True)


@audit_group.command(name="alerts", description="Configure automatic audit reliability alerts.")
@app_commands.guild_only()
@app_commands.describe(enabled="Enable automatic reliability alerts", cooldown_seconds="Cooldown in seconds (60–86400)")
async def audit_alerts_command(interaction: discord.Interaction, enabled: bool, cooldown_seconds: app_commands.Range[int, 60, 86400] = 900) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True); return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.manage")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.manage.", ephemeral=True); return
        settings = await AuditLogService(session).configure_reliability_alerts(interaction.guild.id, actor.id, enabled, cooldown_seconds)
    if enabled and (not settings.enabled or settings.log_channel_id is None):
        await interaction.followup.send("Configure an enabled audit channel with /audit channel first.", ephemeral=True)
    else:
        await interaction.followup.send(f"Automatic audit reliability alerts {'enabled' if enabled else 'disabled'}; cooldown {cooldown_seconds}s.", ephemeral=True)


@audit_group.command(name="retention", description="Configure how long this server's audit history is retained.")
@app_commands.guild_only()
@app_commands.describe(days="Retention in days (30–3,650), or 0 to disable automatic history pruning")
async def audit_retention_command(
    interaction: discord.Interaction, days: app_commands.Range[int, 0, 3650],
) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    if days != 0 and days < 30:
        await interaction.response.send_message("Retention must be 0 (disabled) or between 30 and 3,650 days.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.manage")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.manage.", ephemeral=True)
            return
        await AuditLogService(session).configure_history_retention(interaction.guild.id, actor.id, days)
    state = "disabled" if days == 0 else f"{days} days"
    await interaction.followup.send(f"Audit history retention set to **{state}**.", ephemeral=True)


@audit_group.command(name="stats", description="Show audit notification delivery totals and failure categories.")
@app_commands.guild_only()
async def audit_stats_command(interaction: discord.Interaction) -> None:
    context = _audit_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True); return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        if not (await RBACService(session).check(subject, "logs.view")).allowed:
            await interaction.followup.send("Missing Calypsa permission: logs.view.", ephemeral=True); return
        stats = await AuditLogService(session).notification_statistics(interaction.guild.id)
    lines = ["**Audit notification totals**"]
    for status in ("pending", "processing", "delivered", "failed"):
        lines.append(f"{status.title()}: **{stats['statuses'].get(status, 0)}**")
    lines.append(f"Failure rate: **{stats['failure_rate_percent']:.2f}%**")
    lines.append(f"Pending age: **{stats['pending_age_seconds'] if stats['pending_age_seconds'] is not None else 'n/a'}s**")
    lines.append(f"Processing age: **{stats['processing_age_seconds'] if stats['processing_age_seconds'] is not None else 'n/a'}s**")
    lines.append("**Delivery attempts**")
    lines.extend(f"{outcome.replace('_', ' ').title()}: **{count}**" for outcome, count in stats["attempts"].items())
    if stats["alerts"]:
        lines.append("**Reliability alerts**")
        lines.extend(f"⚠️ {alert.replace('_', ' ').title()}" for alert in stats["alerts"])
    else:
        lines.append("Reliability: **Healthy**")
    lines.append("**Failure categories**")
    lines.extend(f"`{category}`: **{count}**" for category, count in stats["failures"].items())
    if not stats["failures"]:
        lines.append("No recorded terminal failures.")
    await interaction.followup.send("\n".join(lines), ephemeral=True)



automod_group = app_commands.Group(
    name="automod", description="Configure and review Calypsa automatic moderation."
)


def _automod_context(
    interaction: discord.Interaction,
) -> tuple[CalypsaBot, discord.Member, Subject] | None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return None
    client = interaction.client
    if not isinstance(client, CalypsaBot) or client.database is None:
        return None
    actor = interaction.user
    return client, actor, Subject(
        guild_id=interaction.guild.id,
        user_id=actor.id,
        is_guild_owner=(actor.id == interaction.guild.owner_id),
    )


async def _automod_require_manage(
    interaction: discord.Interaction, client: CalypsaBot, subject: Subject,
) -> bool:
    # Keep the shared authorization helper safe for future callers too: every
    # DB-backed check must acknowledge its interaction before opening a session.
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)
    async with client.database.session() as session:
        allowed = (await RBACService(session).check(subject, "automod.manage")).allowed
    if not allowed:
        await interaction.followup.send(
            "Missing Calypsa permission: automod.manage.", ephemeral=True
        )
    return allowed

@automod_group.command(name="status", description="Show AutoMod configuration and current state.")
@app_commands.guild_only()
async def automod_status_command(interaction: discord.Interaction) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        settings = await AutoModService(session).get_settings(interaction.guild.id)
    if settings is None:
        await interaction.followup.send(
            "AutoMod is not configured and is disabled by default. Use /automod enable to start.",
            ephemeral=True,
        )
        return
    await interaction.followup.send(
        "**AutoMod status**\n"
        f"Enabled: **{settings.enabled}**\n"
        f"Anti-spam: **{settings.spam_threshold} messages / {settings.spam_window_seconds}s**\n"
        f"Mention limit: **{settings.mention_limit}** · Emoji limit: **{settings.emoji_limit}**\n"
        f"Attachment limit: **{settings.max_attachments if settings.max_attachments else 'off'}**\n"
        f"Block external links: **{settings.block_links}** · Block Discord invites: **{settings.block_invites}**",
        ephemeral=True,
    )


@automod_group.command(name="enable", description="Enable configured AutoMod checks for this server.")
@app_commands.guild_only()
async def automod_enable_command(interaction: discord.Interaction) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        await AutoModService(session).set_enabled(interaction.guild.id, actor.id, True)
    client._automod_enabled_cache.pop(interaction.guild.id, None)
    await interaction.followup.send(
        "AutoMod enabled. Current checks use conservative defaults; review them with /automod status.",
        ephemeral=True,
    )


@automod_group.command(name="disable", description="Disable automatic message enforcement.")
@app_commands.guild_only()
async def automod_disable_command(interaction: discord.Interaction) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        await AutoModService(session).set_enabled(interaction.guild.id, actor.id, False)
    client._automod_enabled_cache.pop(interaction.guild.id, None)
    await interaction.followup.send(
        "AutoMod disabled. Existing rules and incident history were retained.",
        ephemeral=True,
    )


@automod_group.command(name="configure", description="Adjust AutoMod thresholds and link filters.")
@app_commands.guild_only()
@app_commands.describe(
    spam_threshold="Messages in the window before spam is removed (2–15)",
    spam_window_seconds="Spam detection window in seconds (3–60)",
    mention_limit="Maximum combined user, role and everyone mentions (1–20)",
    emoji_limit="Maximum emoji count per message (0–50)",
    max_attachments="Maximum attachments (0 disables this check; otherwise 1–10)",
    block_links="Delete messages containing external links",
    block_invites="Delete Discord invite links",
)
async def automod_configure_command(
    interaction: discord.Interaction,
    spam_threshold: app_commands.Range[int, 2, 15] | None = None,
    spam_window_seconds: app_commands.Range[int, 3, 60] | None = None,
    mention_limit: app_commands.Range[int, 1, 20] | None = None,
    emoji_limit: app_commands.Range[int, 0, 50] | None = None,
    max_attachments: app_commands.Range[int, 0, 10] | None = None,
    block_links: bool | None = None,
    block_invites: bool | None = None,
) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    values = {
        "spam_threshold": spam_threshold,
        "spam_window_seconds": spam_window_seconds,
        "mention_limit": mention_limit,
        "emoji_limit": emoji_limit,
        "max_attachments": max_attachments,
        "block_links": block_links,
        "block_invites": block_invites,
    }
    values = {key: value for key, value in values.items() if value is not None}
    if not values:
        await interaction.response.send_message(
            "Provide at least one setting to change.", ephemeral=True
        )
        return
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        settings = await AutoModService(session).configure(
            interaction.guild.id, actor.id, **values
        )
    await interaction.followup.send(
        "AutoMod settings updated. "
        f"Spam: {settings.spam_threshold}/{settings.spam_window_seconds}s; "
        f"mentions: {settings.mention_limit}; emoji: {settings.emoji_limit}; "
        f"attachments: {settings.max_attachments}; links: {settings.block_links}; "
        f"invites: {settings.block_invites}.",
        ephemeral=True,
    )


@automod_group.command(name="keyword-add", description="Add a blocked keyword or phrase.")
@app_commands.guild_only()
@app_commands.describe(keyword="Keyword or phrase to block (case-insensitive)")
async def automod_keyword_add_command(interaction: discord.Interaction, keyword: str) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    try:
        async with client.database.session() as session:
            rule = await AutoModService(session).add_rule(
                interaction.guild.id, "keyword", keyword, actor.id
            )
        await interaction.followup.send(
            f"Blocked keyword rule created (ID: {rule.id}).", ephemeral=True
        )
    except ValueError as exc:
        await interaction.followup.send(f"Rule rejected: {exc}", ephemeral=True)


@automod_group.command(name="keyword-remove", description="Remove a blocked keyword rule by its rule ID.")
@app_commands.guild_only()
async def automod_keyword_remove_command(interaction: discord.Interaction, rule_id: int) -> None:
    await _automod_remove_rule(interaction, rule_id, "keyword")


@automod_group.command(name="domain-add", description="Block a domain and all its subdomains.")
@app_commands.guild_only()
@app_commands.describe(domain="Domain only, for example example.com")
async def automod_domain_add_command(interaction: discord.Interaction, domain: str) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    try:
        async with client.database.session() as session:
            rule = await AutoModService(session).add_rule(
                interaction.guild.id, "domain", domain, actor.id
            )
        await interaction.followup.send(
            f"Blocked domain rule created (ID: {rule.id}).", ephemeral=True
        )
    except ValueError as exc:
        await interaction.followup.send(f"Rule rejected: {exc}", ephemeral=True)


async def _automod_remove_rule(
    interaction: discord.Interaction, rule_id: int, expected_type: str,
) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        service = AutoModService(session)
        rule = await session.scalar(
            select(AutoModRule).where(
                AutoModRule.guild_id == interaction.guild.id,
                AutoModRule.id == rule_id,
                AutoModRule.rule_type == expected_type,
            )
        )
        if rule is None:
            await interaction.followup.send("Rule not found.", ephemeral=True)
            return
        removed = await service.remove_rule(interaction.guild.id, rule_id, actor.id)
    await interaction.followup.send(
        f"Removed {expected_type} rule ID {rule_id}." if removed else "Rule not found.",
        ephemeral=True,
    )


@automod_group.command(name="domain-remove", description="Remove a blocked domain rule by its rule ID.")
@app_commands.guild_only()
async def automod_domain_remove_command(interaction: discord.Interaction, rule_id: int) -> None:
    await _automod_remove_rule(interaction, rule_id, "domain")


@automod_group.command(name="rules", description="List configured AutoMod keyword and domain rules.")
@app_commands.guild_only()
async def automod_rules_command(interaction: discord.Interaction) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        rules = await AutoModService(session).list_rules(interaction.guild.id)
    if not rules:
        await interaction.followup.send("No custom AutoMod rules configured.", ephemeral=True)
        return
    lines = [
        f"**#{rule.id}** · {rule.rule_type} · {discord.utils.escape_markdown(rule.value)}"
        for rule in rules[:25]
    ]
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@automod_group.command(name="action-set", description="Set the punishment action for an AutoMod violation type.")
@app_commands.guild_only()
@app_commands.describe(
    rule_type="Violation type: anti_spam, invite_link, anti_link, keyword, blocked_domain, mention_spam, emoji_spam, attachment_limit",
    action="Delete the message only, or delete and timeout the member",
    timeout_minutes="Required for timeout (1–40,320 minutes)",
)
@app_commands.choices(action=[
    app_commands.Choice(name="Delete only", value="delete"),
    app_commands.Choice(name="Delete and timeout", value="timeout"),
])
async def automod_action_set_command(
    interaction: discord.Interaction,
    rule_type: str,
    action: app_commands.Choice[str],
    timeout_minutes: app_commands.Range[int, 1, 40320] | None = None,
) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, actor, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    try:
        async with client.database.session() as session:
            policy = await AutoModService(session).configure_action_policy(
                interaction.guild.id, actor.id, rule_type.casefold(), action.value, timeout_minutes,
            )
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    summary = (
        f"timeout ({policy.timeout_seconds // 60} minute(s))"
        if policy.timeout_seconds else "delete only"
    )
    await interaction.followup.send(
        f"AutoMod action for **{policy.rule_type}** set to **{summary}**.",
        ephemeral=True,
    )


@automod_group.command(name="actions", description="List configured AutoMod punishment actions.")
@app_commands.guild_only()
async def automod_actions_command(interaction: discord.Interaction) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        policies = await AutoModService(session).list_action_policies(interaction.guild.id)
    if not policies:
        await interaction.followup.send(
            "No custom AutoMod punishment actions are configured. All violations use message deletion only.",
            ephemeral=True,
        )
        return
    lines = [
        f"**{item.rule_type}** → {item.action}"
        + (f" ({item.timeout_seconds // 60} minute(s))" if item.timeout_seconds else "")
        for item in policies
    ]
    await interaction.followup.send("**AutoMod punishment actions**\n" + "\n".join(lines), ephemeral=True)


@automod_group.command(name="incidents", description="View recent AutoMod enforcement records.")
@app_commands.guild_only()
@app_commands.describe(limit="Number of recent incidents (1–25)")
async def automod_incidents_command(
    interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 10,
) -> None:
    context = _automod_context(interaction)
    if context is None:
        await interaction.response.send_message("Server database unavailable.", ephemeral=True)
        return
    client, _, subject = context
    await interaction.response.defer(ephemeral=True)
    if not await _automod_require_manage(interaction, client, subject):
        return
    async with client.database.session() as session:
        incidents = await AutoModService(session).recent_incidents(interaction.guild.id, limit)
    if not incidents:
        await interaction.followup.send("No AutoMod incidents recorded yet.", ephemeral=True)
        return
    lines = [
        f"**#{item.id} {item.rule_type}** · <@{item.user_id}> · {item.action} · "
        f"{discord.utils.format_dt(item.created_at, style='R')}"
        for item in incidents
    ]
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@app_commands.command(
    name="permission-catalog",
    description="Browse every registered Calypsa RBAC permission.",
)
@app_commands.guild_only()
@app_commands.describe(page="Catalog page (20 permissions per page)")
async def permission_catalog_command(
    interaction: discord.Interaction,
    page: app_commands.Range[int, 1, 100] = 1,
) -> None:
    try:
        title, description, total = format_permission_catalog_page(
            RBAC_PERMISSION_CATALOG, page, page_size=20,
        )
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    embed = discord.Embed(title=title, description=description, color=discord.Color.blurple())
    navigation = format_permission_catalog_navigation(
        page, total, command_prefix="/permission-catalog page:",
    )
    embed.set_footer(
        text=f"{len(RBAC_PERMISSION_CATALOG)} registered permissions · {navigation}"
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


def register_core_commands(bot: CalypsaBot) -> None:
    for command in (
        ping, status_command, help_command, permissions_command,
        permission_catalog_command, voice_test_command, warn_command,
        timeout_command, mute_command, kick_command, ban_command, softban_command,
        case_command, modstats_command, massban_command, massban_cancel_command,
        massban_requests_command, massban_inspect_command, massban_review_command,
    ):
        bot.tree.add_command(command)
    bot.tree.add_command(role_group)
    bot.tree.add_command(audit_group)
    bot.tree.add_command(automod_group)
    register_parity_commands(bot.tree)
    for command in (purge_command, lock_command, unlock_command, unlock_all_command, slowmode_command, lockdown_command, panic_command):
        bot.tree.add_command(command)
