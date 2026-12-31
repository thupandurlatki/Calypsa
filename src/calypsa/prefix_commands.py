"""Prefix command interface for common Calypsa operations."""
from __future__ import annotations

import re
import asyncio
import io
import logging
from datetime import UTC, datetime, timedelta

import discord
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from discord.ext import commands

from calypsa.automod import AutoModService
from calypsa.audit_logging import AuditLogService
from calypsa.models import AutoModRule
from calypsa.channel_management import ChannelManagementError, ChannelManagementService, is_slowmode_channel, lockdown_channel_order
from calypsa.moderation import ModerationError, ModerationService, format_moderation_failure, parse_massban_member_ids
from calypsa.massban_approvals import MassbanApprovalError, MassbanApprovalService, execute_approved_massban, execute_massban_without_approval
from calypsa.permission_catalog import format_permission_catalog_navigation, format_permission_catalog_page
from calypsa.rbac import RBACService, RBAC_PERMISSION_CATALOG, Subject
from calypsa.security import QuarantineError, QuarantineService
from calypsa.security_monitor import SecurityError, SecurityService
from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService, recovery_outcome_is_ambiguous, restore_structure_snapshot, validate_recovery_preconditions, validate_recovery_resolution
from calypsa.role_lifecycle import (
    RoleLifecycleError, RoleLifecycleService, discord_role_outcome_is_ambiguous,
    temporary_role_grant_is_safe,
)
from calypsa.community import CommunityService
from calypsa.poll_message_utils import build_closed_poll_embeds, mark_unconfirmed_poll_message
from calypsa.community_workflows import CommunityWorkflowService
from calypsa.ticket_panels import deactivate_ticket_panel, format_ticket_panel_inventory, publish_ticket_panel
from calypsa.ticket_history import format_closed_ticket_inventory
from calypsa.ticket_stats import format_ticket_configuration, format_ticket_operations_summary
from calypsa.ticket_finalization import TicketChannelFinalizationView, resolve_closed_ticket_channel
from calypsa.ticket_transcripts import build_ticket_transcript
from calypsa.moderation_blacklist import ModerationBlacklistService
from calypsa.models import CommunityTicket
from calypsa.scheduler import SchedulerError, SchedulerService, parse_schedule_time
from calypsa.help_ui import HelpPaginator, prefix_help_pages
from calypsa.info_commands import (
    channel_info_embed, member_count_embed, role_info_embed,
    server_info_embed, user_info_embed,
)
from calypsa.health import collect_health_snapshot, health_summary
from calypsa.voice_support import run_voice_loopback_test

log = logging.getLogger(__name__)


class PrefixCommands(commands.Cog):
    """Prefix equivalents for frequently used moderation and security actions."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    def _database(self, ctx: commands.Context):
        database = getattr(self.bot, "database", None)
        if database is None:
            raise commands.CommandError("Database is unavailable.")
        if ctx.guild is None or not isinstance(ctx.author, discord.Member):
            raise commands.NoPrivateMessage()
        return database, ctx.guild, ctx.author

    async def _allowed(self, session, guild, actor, permission: str) -> bool:
        subject = Subject(
            guild_id=guild.id, user_id=actor.id,
            is_guild_owner=(actor.id == guild.owner_id),
        )
        return (await RBACService(session).check(subject, permission)).allowed


    @commands.command(name="voice-test")
    async def voice_test_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        state = actor.voice
        if state is None or not isinstance(state.channel, discord.VoiceChannel):
            await ctx.reply("Join a standard voice channel first, then run this command again.", mention_author=False)
            return
        async with database.session() as session:
            allowed = await self._allowed(session, guild, actor, "voice.test")
        if not allowed:
            await ctx.reply("Missing Calypsa permission: voice.test.", mention_author=False)
            return
        try:
            result = await run_voice_loopback_test(state.channel)
        except (RuntimeError, discord.Forbidden, discord.HTTPException, asyncio.TimeoutError) as exc:
            await ctx.reply(f"Voice test failed: {str(exc)[:700]}", mention_author=False)
            return
        except Exception:
            log.exception("Unexpected prefix voice test failure in guild %s.", guild.id)
            await ctx.reply("Voice test failed unexpectedly; inspect the worker logs.", mention_author=False)
            return
        await ctx.reply(result, mention_author=False)

    @commands.command(name="invites", aliases=["invite-stats"])
    async def invites_prefix(self, ctx: commands.Context, target: discord.Member | None = None) -> None:
        """Show confirmed invite attribution for yourself or a member (staff-only for others)."""
        database, guild, actor = self._database(ctx)
        target = target or actor
        async with database.session() as session:
            if target.id != actor.id and not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply(
                    "Missing Calypsa permission: community.manage to view another "
                    "member's invite statistics.",
                    mention_author=False,
                )
                return
            confirmed_count, recent = await CommunityService(session).invite_stats_for_inviter(
                guild.id, target.id, recent_limit=5,
            )
        lines = []
        for item in recent:
            joined_at = item.joined_at
            if joined_at.tzinfo is None:
                joined_at = joined_at.replace(tzinfo=UTC)
            lines.append(f"• <@{item.member_id}> — {discord.utils.format_dt(joined_at, style='R')}")
        description = f"**Confirmed invites:** {confirmed_count}"
        if lines:
            description += "\n\n**Recent confirmed joins**\n" + "\n".join(lines)
        else:
            description += "\n\nNo confirmed invite attributions have been recorded for this member yet."
        embed = discord.Embed(
            title=f"Invite stats · {discord.utils.escape_markdown(target.display_name)}",
            description=description,
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text=(
                "Only confirmed single-use increases count. Ambiguous/unknown joins are excluded; "
                "tracking starts when Calypsa is enabled."
            ),
        )
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="invite-leaderboard", aliases=["invites-top"])
    async def invite_leaderboard_prefix(self, ctx: commands.Context) -> None:
        """Show the top ten inviters using confirmed attribution only."""
        database, guild, _actor = self._database(ctx)
        async with database.session() as session:
            leaderboard = await CommunityService(session).top_invite_leaderboard(guild.id, limit=10)
        lines = [
            f"**{position}.** <@{row['inviter_id']}> — **{row['invite_count']}** confirmed"
            for position, row in enumerate(leaderboard, start=1)
        ]
        description = "\n".join(lines) if lines else "No confirmed invite attributions have been recorded yet."
        embed = discord.Embed(title="Invite leaderboard", description=description, color=discord.Color.gold())
        embed.set_footer(
            text="Only confirmed single-use invite increases are counted. "
            "Ambiguous/unknown joins are excluded.",
        )
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="ping")
    async def ping_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(f"Pong! Gateway latency: **{round(self.bot.latency * 1000)} ms**", mention_author=False)

    @commands.command(name="status")
    async def status_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
        snapshot = await collect_health_snapshot(self.bot)
        state, details = health_summary(snapshot)
        embed = discord.Embed(
            title=f"Calypsa Status · {state}",
            description=details,
            color=discord.Color.green() if state == "Operational" else discord.Color.orange(),
        )
        await ctx.reply(embed=embed, mention_author=False)

    @commands.command(name="warn")
    async def warn_prefix(self, ctx: commands.Context, target: discord.Member, *, reason: str) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                case = await ModerationService(session).execute(guild, actor, target, "warn", reason)
            await ctx.reply(f"Warned {target.mention}. Case **#{case.case_number}**.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(format_moderation_failure(exc), mention_author=False)

    @commands.command(name="timeout", aliases=["mute"])
    async def timeout_prefix(self, ctx: commands.Context, target: discord.Member, minutes: int, *, reason: str) -> None:
        database, guild, actor = self._database(ctx)
        if not 1 <= minutes <= 40320:
            await ctx.reply("Duration must be between 1 and 40,320 minutes (28 days).", mention_author=False)
            return
        try:
            async with database.session() as session:
                case = await ModerationService(session).execute(
                    guild, actor, target, "timeout", reason,
                    duration=timedelta(minutes=minutes),
                )
            await ctx.reply(f"Timed out {target.mention} for {minutes} minute(s). Case **#{case.case_number}**.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(format_moderation_failure(exc), mention_author=False)

    @commands.group(name="mute-role", invoke_without_command=True)
    async def mute_role_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}mute-role setup <role> | apply <member> <minutes> <reason> | remove <member> [reason]")

    @mute_role_prefix.command(name="setup")
    async def mute_role_setup_prefix(self, ctx: commands.Context, role: discord.Role) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                await ModerationService(session).configure_mute_role(guild, actor, role)
            await ctx.reply(f"Configured {role.mention} as the timed mute role. Ensure channel overwrites deny Send Messages, Send Messages in Threads, Add Reactions and Speak.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(f"Mute-role setup denied: {exc}", mention_author=False)

    @mute_role_prefix.command(name="apply")
    async def mute_role_apply_prefix(self, ctx: commands.Context, target: discord.Member, minutes: int, *, reason: str) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                case = await ModerationService(session).apply_role_mute(guild, actor, target, timedelta(minutes=minutes), reason)
            await ctx.reply(f"Applied the configured mute role to {target.mention} for {minutes} minute(s). Case **#{case.case_number}**.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(format_moderation_failure(exc, fallback="Role mute denied"), mention_author=False)

    @mute_role_prefix.command(name="remove")
    async def mute_role_remove_prefix(self, ctx: commands.Context, target: discord.Member, *, reason: str = "Manual role unmute") -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                case = await ModerationService(session).remove_role_mute(guild, actor, target, reason)
            await ctx.reply(f"Removed the configured mute role from {target.mention}. Case **#{case.case_number}**.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(format_moderation_failure(exc, fallback="Role unmute denied"), mention_author=False)

    @commands.command(name="kick")
    async def kick_prefix(self, ctx: commands.Context, target: discord.Member, *, reason: str) -> None:
        await self._moderate(ctx, target, "kick", reason)

    @commands.command(name="ban")
    async def ban_prefix(self, ctx: commands.Context, target: discord.Member, *, reason: str) -> None:
        await self._moderate(ctx, target, "ban", reason)

    async def _moderate(self, ctx, target, action: str, reason: str) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                case = await ModerationService(session).execute(guild, actor, target, action, reason)
            await ctx.reply(f"{action.title()} completed for {target.mention}. Case **#{case.case_number}**.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(format_moderation_failure(exc), mention_author=False)

    @commands.command(name="purge")
    async def purge_prefix(self, ctx: commands.Context, amount: int) -> None:
        database, _, actor = self._database(ctx)
        if not isinstance(ctx.channel, discord.TextChannel):
            return
        try:
            async with database.session() as session:
                deleted = await ChannelManagementService(session).purge(ctx.channel, actor, amount)
            confirmation = await ctx.send(f"Deleted **{deleted}** messages.")
            await confirmation.delete(delay=5)
        except ChannelManagementError as exc:
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

    @commands.command(name="lock")
    async def lock_prefix(self, ctx: commands.Context) -> None:
        await self._channel_action(ctx, "lock")

    @commands.command(name="unlock")
    async def unlock_prefix(self, ctx: commands.Context) -> None:
        await self._channel_action(ctx, "unlock")

    async def _channel_action(self, ctx, action: str) -> None:
        database, _, actor = self._database(ctx)
        if not isinstance(ctx.channel, discord.TextChannel):
            return
        try:
            async with database.session() as session:
                await getattr(ChannelManagementService(session), action)(ctx.channel, actor)
            await ctx.reply(f"Channel {action} completed.", mention_author=False)
        except ChannelManagementError as exc:
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

    @commands.group(name="automod", invoke_without_command=True)
    async def automod_prefix(self, ctx: commands.Context) -> None:
        await ctx.send("Usage: automod status | enable | disable")

    @automod_prefix.command(name="action-set")
    async def automod_action_set_prefix(
        self, ctx: commands.Context, rule_type: str, action: str, timeout_minutes: int | None = None,
    ) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            try:
                policy = await AutoModService(session).configure_action_policy(
                    guild.id, actor.id, rule_type.casefold(), action.casefold(), timeout_minutes,
                )
            except (ValueError, ModerationError) as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        if policy.action == "timeout":
            summary = f"timeout ({policy.timeout_seconds // 60} minute(s))"
        else:
            summary = "delete only"
        await ctx.reply(f"AutoMod action for **{policy.rule_type}** set to **{summary}**.", mention_author=False)

    @automod_prefix.command(name="actions")
    async def automod_actions_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            policies = await AutoModService(session).list_action_policies(guild.id)
        if not policies:
            await ctx.reply("No custom AutoMod punishment actions are configured. All violations use message deletion only.", mention_author=False)
            return
        lines = [
            f"**{item.rule_type}** → {item.action}"
            + (f" ({item.timeout_seconds // 60} minute(s))" if item.timeout_seconds else "")
            for item in policies
        ]
        await ctx.reply("**AutoMod punishment actions**\n" + "\n".join(lines), mention_author=False)

    @automod_prefix.command(name="status")
    async def automod_status_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            settings = await AutoModService(session).get_settings(guild.id)
        if settings is None:
            await ctx.reply("AutoMod is not configured and is disabled.", mention_author=False)
            return
        await ctx.reply(
            f"AutoMod: **{settings.enabled}** · spam **{settings.spam_threshold}/{settings.spam_window_seconds}s** · "
            f"mentions **{settings.mention_limit}** · emoji **{settings.emoji_limit}** · "
            f"attachments **{settings.max_attachments}** · links **{settings.block_links}** · "
            f"invites **{settings.block_invites}**", mention_author=False,
        )

    @automod_prefix.command(name="enable")
    async def automod_enable_prefix(self, ctx: commands.Context) -> None:
        await self._set_automod(ctx, True)

    @automod_prefix.command(name="disable")
    async def automod_disable_prefix(self, ctx: commands.Context) -> None:
        await self._set_automod(ctx, False)

    async def _set_automod(self, ctx, enabled: bool) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            await AutoModService(session).set_enabled(guild.id, actor.id, enabled)
        cache = getattr(self.bot, "_automod_enabled_cache", None)
        if cache is not None:
            cache.pop(guild.id, None)
        await ctx.reply(f"AutoMod {'enabled' if enabled else 'disabled'}.", mention_author=False)

    @commands.group(name="quarantine", invoke_without_command=True)
    async def quarantine_prefix(self, ctx: commands.Context) -> None:
        await ctx.send("Usage: quarantine setup <role> [minimum_account_age_days] | release <member> | disable")

    @quarantine_prefix.command(name="setup")
    async def quarantine_setup_prefix(
        self, ctx: commands.Context, role: discord.Role, min_age_days: int = 7,
    ) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                settings = await QuarantineService(session).configure(guild, actor, role, min_age_days)
            await ctx.reply(
                f"Account-age screening enabled: accounts younger than **{settings.min_account_age_days} days** "
                f"receive {role.mention}.", mention_author=False,
            )
        except QuarantineError as exc:
            await ctx.reply(f"Setup denied: {exc}", mention_author=False)

    @quarantine_prefix.command(name="release")
    async def quarantine_release_prefix(self, ctx: commands.Context, target: discord.Member) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                await QuarantineService(session).release(guild, actor, target)
            await ctx.reply(f"Released {target.mention} from quarantine.", mention_author=False)
        except QuarantineError as exc:
            await ctx.reply(f"Release denied: {exc}", mention_author=False)

    @quarantine_prefix.command(name="disable")
    async def quarantine_disable_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                await QuarantineService(session).disable(guild, actor)
            await ctx.reply("Account-age screening disabled. Existing quarantined members remain quarantined.", mention_author=False)
        except QuarantineError as exc:
            await ctx.reply(f"Action denied: {exc}", mention_author=False)



    @commands.command(name="permission-catalog", aliases=["permissioncatalog", "perm-catalog"])
    async def permission_catalog_prefix(self, ctx: commands.Context, page: int = 1) -> None:
        """Show every registered Calypsa permission, 20 entries per page."""
        try:
            title, description, total = format_permission_catalog_page(
                RBAC_PERMISSION_CATALOG, page, page_size=20,
            )
        except ValueError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        embed = discord.Embed(title=title, description=description, color=discord.Color.blurple())
        navigation = format_permission_catalog_navigation(
            page, total, command_prefix=f"{ctx.clean_prefix}permission-catalog ",
        )
        embed.set_footer(
            text=f"{len(RBAC_PERMISSION_CATALOG)} registered permissions · {navigation}"
        )
        await ctx.reply(embed=embed, mention_author=False)

    # ---- Help and remaining slash-command equivalents -----------------

    @commands.command(name="help", aliases=["commands", "h"])
    async def help_prefix(self, ctx: commands.Context, *, query: str | None = None) -> None:
        """Show every available prefix command with interactive pagination."""
        prefix = ctx.clean_prefix
        if query:
            command = self.bot.get_command(query.strip().lower())
            if command is None:
                await ctx.reply(f"Command not found `{query}`. Use `{prefix}help` to view the command list.", mention_author=False)
                return
            signature = f"{prefix}{command.qualified_name} {command.signature}".rstrip()
            embed = discord.Embed(
                title=signature,
                description=command.help or command.brief or "No description available.",
                color=discord.Color.blurple(),
            )
            if command.aliases:
                embed.add_field(name="Aliases", value=", ".join(f"`{item}`" for item in command.aliases), inline=False)
            if isinstance(command, commands.Group) and command.commands:
                children = []
                for item in sorted(command.commands, key=lambda child: child.name):
                    usage = f"{prefix}{item.qualified_name} {item.signature}".rstrip()
                    detail = (item.brief or item.help or "").splitlines()[0]
                    children.append(f"`{usage}`" + (f" — {detail}" if detail else ""))
                embed.add_field(name="Subcommands", value="\n".join(children)[:1024], inline=False)
            await ctx.reply(embed=embed, mention_author=False)
            return

        try:
            pages = prefix_help_pages(self.bot, prefix)
            view = HelpPaginator(pages, ctx.author.id)
            message = await ctx.reply(embed=pages[0], view=view, mention_author=False)
            view.message = message
        except Exception:
            # Embed Links permission or an unexpected embed/component failure must not
            # make the entire help command unusable. Fall back to plain text.
            log.exception("Rich prefix help failed in guild %s; using text fallback.", ctx.guild.id if ctx.guild else None)
            entries = []
            for item in self.bot.walk_commands():
                if getattr(item, "hidden", False):
                    continue
                qualified = str(getattr(item, "qualified_name", getattr(item, "name", "")))
                if qualified:
                    entries.append(f"`{prefix}{qualified}`")
            entries = sorted(set(entries))
            if not entries:
                await ctx.reply("No prefix commands are currently registered.", mention_author=False)
                return
            header = f"**Calypsa Commands** · Prefix: `{prefix}`\n"
            chunk = header
            for entry in entries:
                addition = entry + " · "
                if len(chunk) + len(addition) > 1800:
                    await ctx.send(chunk.rstrip(" · "))
                    chunk = ""
                chunk += addition
            if chunk:
                await ctx.send(chunk.rstrip(" · "))

    @commands.command(name="softban")
    async def softban_prefix(self, ctx: commands.Context, target: discord.Member, *, reason: str) -> None:
        await self._moderate(ctx, target, "softban", reason)

    @commands.command(name="case")
    async def case_prefix(self, ctx: commands.Context, case_number: int | None = None) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.case.view"):
                await ctx.reply("Missing Calypsa permission: moderation.case.view.", mention_author=False)
                return
            service = ModerationService(session)
            cases = await service.get_cases(guild.id, limit=25)
        if case_number is not None:
            case = next((item for item in cases if item.case_number == case_number), None)
            if case is None:
                await ctx.reply(f"Case not found #{case_number} in the 25 most recent cases.", mention_author=False)
                return
            await ctx.reply(
                f"**Case #{case.case_number}** · {case.action} · **{case.status}**\n"
                f"Target: <@{case.target_user_id}> · Moderator: <@{case.moderator_user_id}>\n"
                f"Reason: {discord.utils.escape_mentions(case.reason)}",
                mention_author=False,
            )
            return
        if not cases:
            await ctx.reply("No moderation cases have been recorded.", mention_author=False)
            return
        lines = [f"**#{item.case_number}** · {item.action} · {item.status} · <@{item.target_user_id}>" for item in cases]
        await ctx.reply("\n".join(lines), mention_author=False)

    @commands.command(name="case-note")
    async def case_note_prefix(self, ctx: commands.Context, case_number: int, *, note: str) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.case.note"):
                await ctx.reply("Missing Calypsa permission: moderation.case.note.", mention_author=False)
                return
        try:
            await ctx.message.delete()
        except (discord.Forbidden, discord.HTTPException):
            await ctx.reply(
                "For privacy, use the /case-note slash command here; Calypsa cannot delete this prefix command message.",
                mention_author=False,
            )
            return
        async with database.session() as session:
            try:
                item = await ModerationService(session).add_case_note(guild.id, case_number, actor.id, note)
            except ValueError as exc:
                await ctx.send(str(exc))
                return
        await ctx.send(f"Added staff note **#{item.id}** to moderation case **#{case_number}**.")

    @commands.command(name="case-notes")
    async def case_notes_prefix(self, ctx: commands.Context, case_number: int) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.case.view"):
                await ctx.reply("Missing Calypsa permission: moderation.case.view.", mention_author=False)
                return
            try:
                notes = await ModerationService(session).get_case_notes(guild.id, case_number)
            except ValueError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        if not notes:
            await ctx.reply(f"No staff notes are attached to case **#{case_number}**.", mention_author=False)
            return
        lines = [
            f"Note #{item.id} · {discord.utils.format_dt(item.created_at, style='F')} · Author ID {item.author_user_id}\n"
            f"{discord.utils.escape_mentions(item.note)}"
            for item in notes[-15:]
        ]
        try:
            await actor.send(f"Staff notes for case #{case_number}\n" + "\n\n".join(lines))
        except discord.Forbidden:
            await ctx.reply(
                "I could not send you the private case notes. Enable server-member DMs and try again, or use the /case-notes slash command for an ephemeral response.",
                mention_author=False,
            )
            return
        await ctx.reply("I sent the case notes to you in a private message.", mention_author=False)

    @commands.group(name="warnings", invoke_without_command=True)
    async def warnings_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}warnings status | configure <threshold> <timeout_minutes> [window_days] | disable")

    @warnings_prefix.command(name="status")
    async def warnings_status_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.warning_policy.manage"):
                await ctx.reply("Missing Calypsa permission: moderation.warning_policy.manage.", mention_author=False)
                return
            policy = await ModerationService(session).get_warning_policy(guild.id)
        if policy is None:
            await ctx.reply("Warning escalation is not configured and is disabled.", mention_author=False)
            return
        await ctx.reply(
            f"Warning escalation: **{'Enabled' if policy.enabled else 'Disabled'}** · "
            f"threshold **{policy.threshold}** · window **{policy.window_seconds // 86400} day(s)** · "
            f"timeout **{policy.timeout_seconds // 60} minute(s)**.",
            mention_author=False,
        )

    @warnings_prefix.command(name="configure")
    async def warnings_configure_prefix(
        self, ctx: commands.Context, threshold: int, timeout_minutes: int, window_days: int = 30,
    ) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.warning_policy.manage"):
                await ctx.reply("Missing Calypsa permission: moderation.warning_policy.manage.", mention_author=False)
                return
            try:
                policy = await ModerationService(session).configure_warning_policy(
                    guild, actor, enabled=True, threshold=threshold,
                    timeout_minutes=timeout_minutes, window_days=window_days,
                )
            except ValueError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        await ctx.reply(
            f"Warning escalation enabled: **{policy.threshold} warnings** within "
            f"**{policy.window_seconds // 86400} day(s)** triggers a **{policy.timeout_seconds // 60}-minute timeout**.",
            mention_author=False,
        )

    @warnings_prefix.command(name="disable")
    async def warnings_disable_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.warning_policy.manage"):
                await ctx.reply("Missing Calypsa permission: moderation.warning_policy.manage.", mention_author=False)
                return
            current = await ModerationService(session).get_warning_policy(guild.id)
            if current is None:
                await ctx.reply("Warning escalation is already disabled.", mention_author=False)
                return
            await ModerationService(session).configure_warning_policy(
                guild, actor, enabled=False, threshold=current.threshold,
                timeout_minutes=max(1, current.timeout_seconds // 60),
                window_days=max(1, current.window_seconds // 86400),
            )
        await ctx.reply("Warning escalation disabled. Existing warning cases were retained.", mention_author=False)

    @commands.command(name="modstats")
    async def modstats_prefix(self, ctx: commands.Context, moderator: discord.Member | None = None) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.case.view"):
                await ctx.reply("Missing Calypsa permission: moderation.case.view.", mention_author=False)
                return
            stats = await ModerationService(session).get_staff_stats(
                guild.id, moderator_user_id=moderator.id if moderator else None
            )
        if not stats:
            await ctx.reply("No completed moderation actions are available.", mention_author=False)
            return
        lines = [
            f"<@{user_id}> · **{action}**: {count} · last action {discord.utils.format_dt(latest, style='R')}"
            for user_id, action, count, latest in stats[:20]
        ]
        await ctx.reply("**Moderation statistics**\n" + "\n".join(lines), mention_author=False)

    @commands.command(name="massban")
    async def massban_prefix(self, ctx: commands.Context, member_ids: str, confirmation: str, *, reason: str) -> None:
        """Usage: massban ID,ID CONFIRM reason — requests approval unless direct-bypass permission is granted."""
        database, guild, actor = self._database(ctx)
        if confirmation.upper() != "CONFIRM":
            await ctx.reply("Explicit confirmation is required. Use: `massban ID,ID CONFIRM reason`.", mention_author=False)
            return
        try:
            ids = parse_massban_member_ids(member_ids)
        except ModerationError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if not reason.strip() or len(reason) > 1000:
            await ctx.reply("Reason must contain 1–1000 characters.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.massban"):
                await ctx.reply("Missing Calypsa permission: moderation.massban.", mention_author=False)
                return
        targets = []
        for user_id in ids:
            target = guild.get_member(user_id)
            if target is None:
                try:
                    target = await guild.fetch_member(user_id)
                except discord.NotFound:
                    await ctx.reply(f"Member ID {user_id} is not a member of this server.", mention_author=False)
                    return
            targets.append(target)
        # Member resolution can take time; re-read RBAC immediately before
        # selecting the direct-execution or second-staff approval path.
        async with database.session() as session:
            subject = Subject(
                guild_id=guild.id, user_id=actor.id,
                is_guild_owner=(actor.id == guild.owner_id),
            )
            rbac = RBACService(session)
            required_permissions = (
                "moderation.massban",
                "moderation.massban.bypass_approval",
                "moderation.ban",
            )
            decisions = await rbac.check_many(subject, required_permissions)
            can_massban = decisions["moderation.massban"].allowed
            bypass = decisions["moderation.massban.bypass_approval"].allowed
            can_ban = decisions["moderation.ban"].allowed
        if not can_massban:
            await ctx.reply("Missing Calypsa permission: moderation.massban.", mention_author=False)
            return
        if bypass and not can_ban:
            await ctx.reply(
                "Missing Calypsa permission: moderation.ban for direct Massban.",
                mention_author=False,
            )
            return
        if bypass:
            try:
                results = await execute_massban_without_approval(
                    database, guild=guild, actor=actor, targets=targets, reason=reason,
                )
            except MassbanApprovalError as exc:
                await ctx.reply(f"Direct massban rejected: {exc}", mention_author=False)
                return
            succeeded = sum(item["status"] == "completed" for item in results)
            lines = [f"• {item['target_id']}: {item['status']}" + (f" (Case #{item['case_number']})" if item.get("case_number") else f" — {item.get('message', '')}") for item in results]
            await ctx.reply(
                f"Direct massban finished: **{succeeded}/{len(results)}** succeeded. Approval bypass was used and audited.\n" + "\n".join(lines),
                mention_author=False,
            )
            return
        try:
            async with database.session() as session:
                request = await MassbanApprovalService(session).create_request(
                    guild=guild, actor=actor,
                    guild_id=guild.id, requester_id=actor.id,
                    target_user_ids=[target.id for target in targets], reason=reason,
                )
                await session.commit()
        except MassbanApprovalError as exc:
            await ctx.reply(f"Massban request rejected: {exc}", mention_author=False)
            return
        await ctx.reply(
            f"Massban request **#{request.id}** submitted for independent staff approval "
            f"({len(targets)} target(s)). No bans have been executed yet.",
            mention_author=False,
        )

    @commands.command(name="massban-cancel")
    async def massban_cancel_prefix(self, ctx: commands.Context, request_id: int) -> None:
        """Cancel your own massban request while it is still awaiting approval."""
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            cancelled = await MassbanApprovalService(session).cancel_request(
                guild=guild, actor=actor, guild_id=guild.id,
                request_id=request_id, requester_id=actor.id,
            )
            if cancelled:
                await session.commit()
        await ctx.reply(
            f"Massban request **#{request_id}** cancelled." if cancelled
            else "Request not found, no longer pending, or it belongs to another requester.",
            mention_author=False,
        )

    @commands.command(name="massban-requests")
    async def massban_requests_prefix(self, ctx: commands.Context) -> None:
        """List massban requests awaiting a second staff member's review."""
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.massban.approve"):
                await ctx.reply("Missing Calypsa permission: moderation.massban.approve.", mention_author=False)
                return
            requests = await MassbanApprovalService(session).list_pending(guild=guild, actor=actor, guild_id=guild.id, limit=5)
            await session.commit()
        if not requests:
            await ctx.reply("There are no massban requests awaiting approval.", mention_author=False)
            return
        lines = [
            f"**#{item.id}** · requester ID `{item.requester_id}` · "
            f"targets: {', '.join(str(target_id) for target_id in item.target_user_ids)} · "
            f"expires {discord.utils.format_dt(item.expires_at, style='R')}\n"
            f"Reason: {discord.utils.escape_mentions(discord.utils.escape_markdown(item.reason[:120]))}"
            for item in requests
        ]
        try:
            await actor.send("**Pending massban approvals**\n" + "\n".join(lines))
            await ctx.reply("Pending massban request details were sent to your DMs.", mention_author=False)
        except discord.Forbidden:
            await ctx.reply("I could not DM you the pending massban details. Enable DMs and try again.", mention_author=False)

    @commands.command(name="massban-inspect")
    async def massban_inspect_prefix(self, ctx: commands.Context, request_id: int) -> None:
        """Inspect a massban request and per-target execution state privately."""
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            request = await MassbanApprovalService(session).get_request(
                guild=guild, actor=actor, guild_id=guild.id, request_id=request_id,
            )
            if request is not None and request.requester_id != actor.id:
                if not await self._allowed(session, guild, actor, "moderation.massban.approve"):
                    await ctx.reply("Missing Calypsa permission: moderation.massban.approve.", mention_author=False)
                    return
        if request is None:
            await ctx.reply("Massban request not found in this server.", mention_author=False)
            return
        result_lines = [
            f"• `{item.get('target_id')}` — {item.get('status')}"
            + (f" · Case #{item.get('case_number')}" if item.get("case_number") else "")
            + (f" · {discord.utils.escape_mentions(str(item.get('message', ''))[:200])}" if item.get("message") else "")
            for item in (request.results or [])
        ]
        body = (
            f"**Massban request #{request.id}**\n"
            f"Status: **{request.status}**\n"
            f"Requester ID: `{request.requester_id}` · Reviewer ID: `{request.reviewer_id or '—'}`\n"
            f"Targets: {', '.join(str(item) for item in request.target_user_ids)}\n"
            f"Reason: {discord.utils.escape_mentions(discord.utils.escape_markdown(request.reason[:500]))}\n"
            f"Expires: {discord.utils.format_dt(request.expires_at, style='R')}\n"
            + ("**Per-target results**\n" + "\n".join(result_lines) if result_lines else "No target execution has started.")
        )
        try:
            await actor.send(body)
            await ctx.reply("Massban request details sent to your DMs.", mention_author=False)
        except discord.Forbidden:
            await ctx.reply("I could not DM the request details. Enable DMs and try again.", mention_author=False)

    @commands.command(name="massban-review")
    async def massban_review_prefix(
        self, ctx: commands.Context, request_id: int, decision: str, *, note: str = "",
    ) -> None:
        """Usage: massban-review REQUEST_ID approve|reject [note] — requester cannot review own request."""
        database, guild, actor = self._database(ctx)
        normalized = decision.strip().lower()
        if normalized not in {"approve", "reject"}:
            await ctx.reply("Decision must be `approve` or `reject`.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.massban.approve"):
                await ctx.reply("Missing Calypsa permission: moderation.massban.approve.", mention_author=False)
                return
            if normalized == "approve" and not await self._allowed(session, guild, actor, "moderation.ban"):
                await ctx.reply("Missing Calypsa permission: moderation.ban.", mention_author=False)
                return
        if normalized == "approve":
            if not actor.guild_permissions.ban_members:
                await ctx.reply("You need Discord Ban Members permission to execute an approved batch.", mention_author=False)
                return
            if guild.me is None or not guild.me.guild_permissions.ban_members:
                await ctx.reply("Calypsa is missing Discord Ban Members permission.", mention_author=False)
                return
        try:
            async with database.session() as session:
                reviewed = await MassbanApprovalService(session).review_request(
                    guild=guild, actor=actor,
                    guild_id=guild.id, request_id=request_id,
                    approve=(normalized == "approve"), note=note,
                )
                await session.commit()
        except MassbanApprovalError as exc:
            await ctx.reply(f"Massban review rejected: {exc}", mention_author=False)
            return
        if not reviewed:
            existing = None
            if normalized == "approve":
                async with database.session() as session:
                    existing = await MassbanApprovalService(session).get_request(
                        guild=guild, actor=actor, guild_id=guild.id, request_id=request_id,
                    )
            if existing is None or existing.status != "approved" or existing.reviewer_id != actor.id:
                await ctx.reply(
                    "Request not found, expired, already reviewed, or you are its requester. "
                    "Only the reviewer who already approved it may resume an unclaimed approval.",
                    mention_author=False,
                )
                return
        if normalized == "reject" and reviewed:
            await ctx.reply(f"Massban request **#{request_id}** rejected.", mention_author=False)
            return
        outcome = await execute_approved_massban(
            database, guild=guild, reviewer=actor, request_id=request_id,
        )
        if outcome is None:
            await ctx.reply("The request was approved but could not be claimed for execution. Inspect its state.", mention_author=False)
            return
        status, results = outcome
        summary = "\n".join(
            f"• `{item['target_id']}` — {item['status']}"
            + (f" · Case #{item['case_number']}" if item.get("case_number") else "")
            for item in results
        )
        try:
            await actor.send(
                f"Massban request **#{request_id}** finished with status **{status}**.\n{summary}"
            )
            await ctx.reply(
                f"Massban request **#{request_id}** finished with status **{status}**. Results sent by DM.",
                mention_author=False,
            )
        except discord.Forbidden:
            await ctx.reply(
                f"Massban request **#{request_id}** finished with status **{status}**, "
                "but I could not DM the per-target results. Check the request record and moderation cases.",
                mention_author=False,
            )

    @commands.command(name="slowmode")
    async def slowmode_prefix(self, ctx: commands.Context, seconds: int) -> None:
        database, _, actor = self._database(ctx)
        if not isinstance(ctx.channel, discord.TextChannel):
            return
        try:
            async with database.session() as session:
                await ChannelManagementService(session).slowmode(ctx.channel, actor, seconds)
            await ctx.reply(f"Slowmode set to **{seconds}s**.", mention_author=False)
        except ChannelManagementError as exc:
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

    @commands.command(name="lockdown")
    async def lockdown_prefix(
        self, ctx: commands.Context, mode: str, seconds: str | None = None,
    ) -> None:
        """Modes: full, slow [seconds], disable (no confirmation prompt); global slowmode requires channels.lockdown.

        Use `;lockdown full`, `;lockdown slow [seconds]`, or `;lockdown disable`.
        Use `;lockdown slow 0` to restore pre-lockdown slowmode values.
        Global slowmode requires channels.lockdown.
        """

        await self._lockdown(ctx, mode, seconds)

    @commands.command(name="panic")
    async def panic_prefix(self, ctx: commands.Context) -> None:
        """Immediately perform the same full lockdown as the slash /panic command."""
        await self._lockdown(ctx, "full")

    async def _lockdown(
        self, ctx: commands.Context, mode: str, seconds: str | None = None,
    ) -> None:
        database, guild, actor = self._database(ctx)
        mode = mode.strip().casefold()
        if mode == "slow":
            # Global slowmode is a server-wide emergency action, not merely the
            # ordinary per-channel slowmode command. Require the global grant
            # before iterating channels; each channel still rechecks slowmode RBAC.
            subject = Subject(
                guild_id=guild.id,
                user_id=actor.id,
                is_guild_owner=(actor.id == guild.owner_id),
            )
            async with database.session() as session:
                if not (await RBACService(session).check(subject, "channels.lockdown")).allowed:
                    await ctx.reply(
                        "Missing Calypsa permission: channels.lockdown.",
                        mention_author=False,
                    )
                    return
            if seconds is None:
                duration = 5
            elif seconds.strip().casefold() in {"disable", "off", "0"}:
                duration = 0
            else:
                try:
                    duration = int(seconds)
                except ValueError:
                    await ctx.reply("Use `;lockdown slow [seconds]` or `;lockdown slow disable`.", mention_author=False)
                    return
            targets = [
                channel for channel in guild.channels
                if is_slowmode_channel(channel)
            ]
            if not targets:
                await ctx.reply("No message-capable channels are available for slowmode.", mention_author=False)
                return
            semaphore = asyncio.Semaphore(5)

            async def update_channel(channel: discord.abc.GuildChannel) -> tuple[bool, str | None]:
                # Bound concurrent Discord API/database operations to reduce total
                # execution time without creating an unbounded request burst.
                async with semaphore:
                    try:
                        async with database.session() as session:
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
                            "Server-wide slowmode update failed for channel %s (%s).",
                            channel.name, channel.id,
                        )
                        return False, f"#{channel.name}: unexpected error"

            async with ctx.typing():
                outcomes = await asyncio.gather(
                    *(update_channel(channel) for channel in targets)
                )
            updated = sum(1 for success, _ in outcomes if success)
            failures = [failure for _, failure in outcomes if failure is not None]
            action = "restored pre-lockdown values" if duration == 0 else f"set to {duration}s"
            result = (
                f"Server-wide slowmode {action}.\n"
                f"Updated: {updated}/{len(targets)} message-capable channels.\n"
                f"Failed/skipped: {len(failures)}"
            )
            if failures:
                result += "\n" + "\n".join(failures[:10])
                if len(failures) > 10:
                    result += f"\n…and {len(failures) - 10} more."
            await ctx.send(result)
            return
        if mode in {"disable", "off", "restore"}:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            async with database.session() as session:
                if not (await RBACService(session).check(subject, "channels.lockdown")).allowed:
                    await ctx.reply("Missing Calypsa permission: channels.lockdown.", mention_author=False)
                    return
                service = ChannelManagementService(session)
                restored, lock_failures = await service.unlock_all(
                    guild, actor, allow_lockdown=True,
                )
                slowmode_restored, slowmode_failures = await service.restore_lockdown_slowmodes(
                    guild, actor, allow_lockdown=True,
                )
            failures = [*lock_failures, *slowmode_failures]
            summary = (
                f"✅ **Full-server lockdown successfully disabled.**\n"
                f"Channel locks restored: {restored}\n"
                f"Slowmode settings restored: {slowmode_restored}\n"
                f"Failed/skipped: {len(failures)}"
            )
            if failures:
                summary += "\n" + "\n".join(failures[:10])
                if len(failures) > 10:
                    summary += f"\n…and {len(failures) - 10} more."
            await ctx.send(summary)
            return
        if mode != "full":
            await ctx.reply("Use `;lockdown full`, `;lockdown slow [seconds]`, or `;lockdown disable`.", mention_author=False)
            return
        # Cover all guild channel types, including categories. Threads inherit
        # the permissions of their parent channel and are covered by that lock.
        # Capture child-channel overwrites before category locks propagate to synced children.
        channels = lockdown_channel_order(guild.channels)
        if not channels:
            await ctx.reply("No server channels are available for lockdown.", mention_author=False)
            return
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        async with database.session() as session:
            rbac = RBACService(session)
            if not (await rbac.check(subject, "channels.lockdown")).allowed:
                await ctx.reply("Missing Calypsa permission: channels.lockdown.", mention_author=False)
                return
        locked_count = 0
        failures = []
        for channel in channels:
            try:
                async with database.session() as session:
                    await ChannelManagementService(session).lock(
                        channel, actor, allow_lockdown=True,
                    )
                locked_count += 1
            except ChannelManagementError as exc:
                failures.append(f"{channel.name}: {exc}")
            except Exception:
                log.exception("Prefix lockdown failed for channel %s", channel.id)
                failures.append(f"{channel.name}: unexpected internal error")
        if failures:
            await ctx.send(f"Full-server lockdown partially completed: {locked_count}/{len(channels)} channels locked; {len(failures)} failed.")
            return
        await ctx.send("✅ Full-server lockdown successful.")

    @commands.command(name="permissions", aliases=["perms", "myperms"])
    async def permissions_prefix(self, ctx: commands.Context, target: discord.Member | None = None) -> None:
        """Show effective Calypsa permissions for yourself or another member."""
        database, guild, actor = self._database(ctx)
        subject_member = target or actor
        subject = Subject(guild_id=guild.id, user_id=subject_member.id, is_guild_owner=(subject_member.id == guild.owner_id))
        from calypsa.rbac import RBAC_PERMISSION_CATALOG
        async with database.session() as session:
            service = RBACService(session)
            decision_map = await service.check_many(subject, RBAC_PERMISSION_CATALOG)
            decisions = [(key, decision_map[key]) for key in RBAC_PERMISSION_CATALOG]
        granted = [(key, decision) for key, decision in decisions if decision.allowed]
        denied = [(key, decision) for key, decision in decisions if not decision.allowed]
        lines = [f"Effective Calypsa permissions for {subject_member}", f"Granted: {len(granted)} · Not granted: {len(denied)}"]
        lines.extend(f"YES {key}" + (f" · via {decision.matched_by}" if decision.matched_by else "") for key, decision in granted)
        lines.extend(f"NO  {key}" for key, decision in denied)
        output = "\n".join(lines)
        for offset in range(0, len(output), 1900):
            await ctx.reply(output[offset:offset + 1900], mention_author=False)
    # RBAC role commands use Calypsa's internal roles, not Discord roles.
    @commands.group(name="role", invoke_without_command=True)
    async def role_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: `{ctx.clean_prefix}role list/create/delete/assign/revoke/permission`")

    @role_prefix.command(name="list")
    async def role_list_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "rbac.manage"):
                await ctx.reply("Missing Calypsa permission: rbac.manage.", mention_author=False)
                return
            roles = await RBACService(session).list_roles(guild.id)
        if not roles:
            await ctx.reply("No Calypsa roles configured.", mention_author=False)
            return
        await ctx.reply("\n".join(
            f"**{role.name}** · ID `{role.id}` · Priority {role.priority}" + (" · Built-in" if role.is_system else "")
            for role in roles[:25]
        ), mention_author=False)

    @role_prefix.command(name="create")
    async def role_create_prefix(self, ctx: commands.Context, priority: int, *, name: str) -> None:
        database, guild, actor = self._database(ctx)
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        try:
            async with database.session() as session:
                role = await RBACService(session).create_role(guild.id, name, priority, subject)
                await session.commit()
            await ctx.reply(f"Created Calypsa role **{role.name}** · ID `{role.id}` · priority {role.priority}.", mention_author=False)
        except (ValueError, PermissionError) as exc:
            await ctx.reply(f"Role creation denied: {exc}", mention_author=False)

    @role_prefix.command(name="delete")
    async def role_delete_prefix(self, ctx: commands.Context, role_id: int) -> None:
        database, guild, actor = self._database(ctx)
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        try:
            async with database.session() as session:
                await RBACService(session).delete_role(guild.id, role_id, subject)
                await session.commit()
            await ctx.reply(f"Deleted Calypsa role ID `{role_id}`.", mention_author=False)
        except (ValueError, PermissionError) as exc:
            await ctx.reply(f"Role deletion denied: {exc}", mention_author=False)

    @role_prefix.command(name="assign")
    async def role_assign_prefix(self, ctx: commands.Context, target: discord.Member, role_id: int) -> None:
        await self._change_managed_role(ctx, target, role_id, True)

    @role_prefix.command(name="revoke")
    async def role_revoke_prefix(self, ctx: commands.Context, target: discord.Member, role_id: int) -> None:
        await self._change_managed_role(ctx, target, role_id, False)

    async def _change_managed_role(self, ctx, target, role_id: int, assign: bool) -> None:
        database, guild, actor = self._database(ctx)
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        try:
            async with database.session() as session:
                service = RBACService(session)
                if assign:
                    await service.assign_role(guild.id, target.id, role_id, subject)
                else:
                    await service.revoke_role(guild.id, target.id, role_id, subject)
                await session.commit()
            await ctx.reply(f"{'Assigned' if assign else 'Revoked'} Calypsa role `{role_id}` {'to' if assign else 'from'} {target.mention}.", mention_author=False)
        except (ValueError, PermissionError) as exc:
            await ctx.reply(f"Role action denied: {exc}", mention_author=False)

    @role_prefix.command(name="permission")
    async def role_permission_prefix(self, ctx: commands.Context, role_id: int, permission: str, enabled: bool) -> None:
        database, guild, actor = self._database(ctx)
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        try:
            async with database.session() as session:
                await RBACService(session).set_role_permission(role_id, permission, enabled, subject)
                await session.commit()
            await ctx.reply(f"Permission `{permission}` {'granted' if enabled else 'removed'} on role `{role_id}`.", mention_author=False)
        except (ValueError, PermissionError) as exc:
            await ctx.reply(f"Role permission update denied: {exc}", mention_author=False)

    # Audit logging commands
    @commands.group(name="audit", invoke_without_command=True)
    async def audit_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: `{ctx.clean_prefix}audit status/channel/disable/alerts/retention/recent/case/resource/export/failed/retry/inspect/stats`")

    @audit_prefix.command(name="status")
    async def audit_status_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
            audit_service = AuditLogService(session)
            settings = await audit_service.get_settings(guild.id)
            reservation = audit_service.reliability_alert_reservation_diagnostics(settings)
        if settings is None or not settings.enabled or settings.log_channel_id is None:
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
        await ctx.reply(
            "Audit history is stored in PostgreSQL. "
            f"{destination}. History retention: **{history_retention}**.\n"
            f"Automatic reliability alerts: **{'Enabled' if alert_enabled else 'Disabled'}** "
            f"· cooldown **{cooldown}s** · delivery state **{alert_state}** · reservation **{reservation_state}**"
            f" · lease age **{reservation_age} / {reservation['lease_seconds']}s** · last sent **{last_sent}**.",
            mention_author=False,
        )

    @audit_prefix.command(name="channel")
    async def audit_channel_prefix(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        database, guild, actor = self._database(ctx)
        if not channel.permissions_for(guild.me).send_messages:
            await ctx.reply("Calypsa cannot send messages in that channel.", mention_author=False)
            return
        try:
            async with database.session() as session:
                if not await self._allowed(session, guild, actor, "logs.manage"):
                    await ctx.reply("Missing Calypsa permission: logs.manage.", mention_author=False)
                    return
                await AuditLogService(session).set_log_channel(guild.id, channel.id, actor.id)
            await ctx.reply(f"Audit notifications enabled in {channel.mention}.", mention_author=False)
        except Exception:
            log.exception("Audit channel update failed")
            await ctx.reply("Could not update audit channel.", mention_author=False)

    @audit_prefix.command(name="disable")
    async def audit_disable_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.manage"):
                await ctx.reply("Missing Calypsa permission: logs.manage.", mention_author=False)
                return
            await AuditLogService(session).disable_notifications(guild.id, actor.id)
        await ctx.reply("Discord audit notifications disabled; database history is retained.", mention_author=False)

    @audit_prefix.command(name="recent")
    async def audit_recent_prefix(self, ctx: commands.Context, limit: int = 15) -> None:
        database, guild, actor = self._database(ctx)
        if not 1 <= limit <= 25:
            await ctx.reply("Limit must be between 1 and 25.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
            entries = await AuditLogService(session).recent(guild.id, limit)
        if not entries:
            await ctx.reply("No audit events recorded yet.", mention_author=False)
            return
        lines = []
        for item in entries:
            actor_text = f"<@{item.actor_id}>" if item.actor_id else "Unknown/system"
            target_text = f" · target <@{item.target_id}>" if item.target_id else ""
            channel_text = f" · channel <#{item.channel_id}>" if item.channel_id else ""
            lines.append(f"**#{item.id} {item.event_type}** · {actor_text}{target_text}{channel_text}")
        await ctx.reply("\n".join(lines), mention_author=False)

    @audit_prefix.command(name="case")
    async def audit_case_prefix(
        self, ctx: commands.Context, case_number: int, limit: int = 15,
    ) -> None:
        database, guild, actor = self._database(ctx)
        if case_number < 1:
            await ctx.reply("Case number must be positive.", mention_author=False)
            return
        if not 1 <= limit <= 25:
            await ctx.reply("Limit must be between 1 and 25.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
            entries = await AuditLogService(session).recent_for_case(guild.id, case_number, limit)
        if not entries:
            await ctx.reply(f"No audit events are linked to moderation case #{case_number} in this server.", mention_author=False)
            return
        lines = [f"**Audit events for moderation case #{case_number}**"]
        for item in entries:
            actor_text = f"<@{item.actor_id}>" if item.actor_id else "Unknown/system"
            target_text = f" · target <@{item.target_id}>" if item.target_id else ""
            channel_text = f" · channel <#{item.channel_id}>" if item.channel_id else ""
            lines.append(f"**#{item.id} {item.event_type}** · {actor_text}{target_text}{channel_text}")
        await ctx.reply("\n".join(lines)[:1900], mention_author=False)

    @audit_prefix.command(name="resource")
    async def audit_resource_prefix(
        self, ctx: commands.Context, resource_type: str, resource_id: int, limit: int = 15,
    ) -> None:
        database, guild, actor = self._database(ctx)
        kind = resource_type.strip().lower()
        if kind not in {"discord_channel", "discord_role"}:
            await ctx.reply("Resource type must be discord_channel or discord_role.", mention_author=False)
            return
        if resource_id <= 0 or not 1 <= limit <= 25:
            await ctx.reply("Resource ID must be positive and limit must be between 1 and 25.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
            entries = await AuditLogService(session).recent_for_resource(guild.id, kind, resource_id, limit)
        if not entries:
            await ctx.reply(f"No audit events are linked to {kind} {resource_id} in this server.", mention_author=False)
            return
        lines = [f"**Audit events for {kind} {resource_id}**"]
        for item in entries:
            actor_text = f"<@{item.actor_id}>" if item.actor_id else "Unknown/system"
            target_text = f" · target <@{item.target_id}>" if item.target_id else ""
            channel_text = f" · channel <#{item.channel_id}>" if item.channel_id else ""
            lines.append(f"**#{item.id} {item.event_type}** · {actor_text}{target_text}{channel_text}")
        await ctx.reply("\n".join(lines)[:1900], mention_author=False)

    @audit_prefix.command(name="export")
    async def audit_export_prefix(
        self, ctx: commands.Context, days: int = 30, limit: int = 1000,
    ) -> None:
        database, guild, actor = self._database(ctx)
        if not 1 <= days <= 90:
            await ctx.reply("Export window must be between 1 and 90 days.", mention_author=False)
            return
        if not 1 <= limit <= 1000:
            await ctx.reply("Export limit must be between 1 and 1,000.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
            payload, count, truncated = await AuditLogService(session).export_csv(
                guild.id, days=days, limit=limit,
            )
        if count == 0:
            await ctx.reply("No audit events were found in that time window.", mention_author=False)
            return
        filename = f"calypsa-audit-{guild.id}-{datetime.now(UTC):%Y%m%d}.csv"
        note = f"Exported {count} audit events from the last {days} days."
        if truncated:
            note += " The requested row limit was reached; increase the limit or narrow the date window."
        try:
            await ctx.author.send(
                note, file=discord.File(io.BytesIO(payload), filename=filename),
            )
        except discord.Forbidden:
            await ctx.reply("I could not send the audit export because your DMs are closed.", mention_author=False)
            return
        await ctx.reply("Your audit export was sent to your DMs.", mention_author=False)

    @audit_prefix.command(name="failed")
    async def audit_failed_prefix(self, ctx: commands.Context, limit: int = 10) -> None:
        database, guild, actor = self._database(ctx)
        if not 1 <= limit <= 25:
            await ctx.reply("Limit must be between 1 and 25.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False)
                return
            rows = await AuditLogService(session).failed_notifications(guild.id, limit)
        if not rows:
            await ctx.reply("No failed audit notifications are eligible for recovery.", mention_author=False)
            return
        lines = []
        for row in rows:
            stamp = discord.utils.format_dt(row.created_at, style="R") if row.created_at else "unknown time"
            lines.append(f"**Outbox #{row.id}** · channel <#{row.channel_id}> · failure: `{row.last_failure_category or 'unknown'}` · attempts: {row.attempts} · {stamp}")
        await ctx.reply("\n".join(lines), mention_author=False)

    @audit_prefix.command(name="retry")
    async def audit_retry_prefix(self, ctx: commands.Context, outbox_id: int) -> None:
        database, guild, actor = self._database(ctx)
        if outbox_id < 1:
            await ctx.reply("Outbox ID must be a positive integer.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.manage"):
                await ctx.reply("Missing Calypsa permission: logs.manage.", mention_author=False)
                return
            result = await AuditLogService(session).retry_failed_notification(guild.id, outbox_id, actor.id)
        if result is None:
            await ctx.reply("That outbox item is not failed, is already claimed, or does not belong to this server.", mention_author=False)
            return
        await ctx.reply(
            f"Audit notification **#{outbox_id}** was requeued. Previous failure: `{result['previous_failure'] or 'unknown'}`. The action was recorded in audit history.",
            mention_author=False,
        )

    @audit_prefix.command(name="inspect")
    async def audit_inspect_prefix(self, ctx: commands.Context, outbox_id: int) -> None:
        database, guild, actor = self._database(ctx)
        if outbox_id < 1:
            await ctx.reply("Outbox ID must be a positive integer.", mention_author=False); return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False); return
            detail = await AuditLogService(session).notification_diagnostics(guild.id, outbox_id)
        if detail is None:
            await ctx.reply("No audit notification with that ID exists in this server.", mention_author=False); return
        lines = [f"**Outbox #{detail['outbox_id']}** · channel <#{detail['channel_id']}>",
                 f"Status: **{detail['status']}** · attempts: **{detail['attempts']}**",
                 f"Last failure: `{detail['failure_category'] or 'none'}`",
                 f"Created: {discord.utils.format_dt(detail['created_at'], style='R')}",
                 "**Attempt history (newest first):**"]
        for attempt in detail["history"]:
            finished = discord.utils.format_dt(attempt.finished_at, style="R") if attempt.finished_at else "in progress"
            retry = f" · retry delay {attempt.retry_delay_seconds:.2f}s" if attempt.retry_delay_seconds is not None else ""
            lines.append(f"#{attempt.id} · attempt {attempt.attempt_number} · **{attempt.outcome}** · {attempt.failure_category or 'no error'} · {finished}{retry}")
        await ctx.reply("\n".join(lines)[:1900], mention_author=False)

    @audit_prefix.command(name="alerts")
    async def audit_alerts_prefix(self, ctx: commands.Context, enabled: bool, cooldown_seconds: int = 900) -> None:
        database, guild, actor = self._database(ctx)
        if not 60 <= cooldown_seconds <= 86400:
            await ctx.reply("Cooldown must be between 60 and 86400 seconds.", mention_author=False); return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.manage"):
                await ctx.reply("Missing Calypsa permission: logs.manage.", mention_author=False); return
            settings = await AuditLogService(session).configure_reliability_alerts(guild.id, actor.id, enabled, cooldown_seconds)
        if enabled and (not settings.enabled or settings.log_channel_id is None):
            await ctx.reply("Configure an enabled audit channel with audit channel first.", mention_author=False)
        else:
            await ctx.reply(f"Automatic audit reliability alerts {'enabled' if enabled else 'disabled'}; cooldown {cooldown_seconds}s.", mention_author=False)

    @audit_prefix.command(name="retention")
    async def audit_retention_prefix(self, ctx: commands.Context, days: int) -> None:
        database, guild, actor = self._database(ctx)
        if days != 0 and not 30 <= days <= 3650:
            await ctx.reply("Retention must be 0 (disabled) or between 30 and 3,650 days.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.manage"):
                await ctx.reply("Missing Calypsa permission: logs.manage.", mention_author=False)
                return
            await AuditLogService(session).configure_history_retention(guild.id, actor.id, days)
        state = "disabled" if days == 0 else f"{days} days"
        await ctx.reply(f"Audit history retention set to **{state}**.", mention_author=False)

    @audit_prefix.command(name="stats")
    async def audit_stats_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "logs.view"):
                await ctx.reply("Missing Calypsa permission: logs.view.", mention_author=False); return
            stats = await AuditLogService(session).notification_statistics(guild.id)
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
        await ctx.reply("\n".join(lines), mention_author=False)

    # Full AutoMod prefix management parity
    @automod_prefix.command(name="configure")
    async def automod_configure_prefix(
        self, ctx: commands.Context, spam_threshold: int | None = None,
        spam_window_seconds: int | None = None, mention_limit: int | None = None,
        emoji_limit: int | None = None, max_attachments: int | None = None,
        block_links: bool | None = None, block_invites: bool | None = None,
    ) -> None:
        database, guild, actor = self._database(ctx)
        values = {
            "spam_threshold": spam_threshold, "spam_window_seconds": spam_window_seconds,
            "mention_limit": mention_limit, "emoji_limit": emoji_limit,
            "max_attachments": max_attachments, "block_links": block_links,
            "block_invites": block_invites,
        }
        values = {key: value for key, value in values.items() if value is not None}
        if not values:
            await ctx.reply("Provide at least one setting. Example: `automod configure 5 8 5 10 5 false true`.", mention_author=False)
            return
        try:
            async with database.session() as session:
                if not await self._allowed(session, guild, actor, "automod.manage"):
                    await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                    return
                settings = await AutoModService(session).configure(guild.id, actor.id, **values)
            await ctx.reply(
                f"AutoMod updated · spam {settings.spam_threshold}/{settings.spam_window_seconds}s · "
                f"mentions {settings.mention_limit} · emoji {settings.emoji_limit} · "
                f"attachments {settings.max_attachments} · links {settings.block_links} · invites {settings.block_invites}.",
                mention_author=False,
            )
        except ValueError as exc:
            await ctx.reply(f"Invalid AutoMod configuration: {exc}", mention_author=False)

    @automod_prefix.command(name="keyword-add")
    async def automod_keyword_add_prefix(self, ctx: commands.Context, *, keyword: str) -> None:
        await self._automod_add_rule(ctx, "keyword", keyword)

    @automod_prefix.command(name="domain-add")
    async def automod_domain_add_prefix(self, ctx: commands.Context, *, domain: str) -> None:
        await self._automod_add_rule(ctx, "domain", domain)

    async def _automod_add_rule(self, ctx, rule_type: str, value: str) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                if not await self._allowed(session, guild, actor, "automod.manage"):
                    await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                    return
                rule = await AutoModService(session).add_rule(guild.id, rule_type, value, actor.id)
            await ctx.reply(f"Created {rule_type} rule ID `{rule.id}`.", mention_author=False)
        except ValueError as exc:
            await ctx.reply(f"Rule rejected: {exc}", mention_author=False)

    @automod_prefix.command(name="keyword-remove")
    async def automod_keyword_remove_prefix(self, ctx: commands.Context, rule_id: int) -> None:
        await self._automod_remove_rule_prefix(ctx, rule_id, "keyword")

    @automod_prefix.command(name="domain-remove")
    async def automod_domain_remove_prefix(self, ctx: commands.Context, rule_id: int) -> None:
        await self._automod_remove_rule_prefix(ctx, rule_id, "domain")

    async def _automod_remove_rule_prefix(self, ctx, rule_id: int, expected_type: str) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            rule = await session.scalar(select(AutoModRule).where(
                AutoModRule.guild_id == guild.id, AutoModRule.id == rule_id,
                AutoModRule.rule_type == expected_type,
            ))
            if rule is None:
                await ctx.reply("Rule not found.", mention_author=False)
                return
            await AutoModService(session).remove_rule(guild.id, rule_id, actor.id)
        await ctx.reply(f"Removed {expected_type} rule ID `{rule_id}`.", mention_author=False)

    @automod_prefix.command(name="rules")
    async def automod_rules_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            rules = await AutoModService(session).list_rules(guild.id)
        if not rules:
            await ctx.reply("No custom AutoMod rules configured.", mention_author=False)
            return
        await ctx.reply("\n".join(
            f"**#{rule.id}** · {rule.rule_type} · {discord.utils.escape_markdown(rule.value)}"
            for rule in rules[:25]
        ), mention_author=False)

    @automod_prefix.command(name="incidents")
    async def automod_incidents_prefix(self, ctx: commands.Context, limit: int = 10) -> None:
        database, guild, actor = self._database(ctx)
        if not 1 <= limit <= 25:
            await ctx.reply("Limit must be between 1 and 25.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automod.manage"):
                await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                return
            incidents = await AutoModService(session).recent_incidents(guild.id, limit)
        if not incidents:
            await ctx.reply("No AutoMod incidents recorded yet.", mention_author=False)
            return
        await ctx.reply("\n".join(
            f"**#{item.id} {item.rule_type}** · <@{item.user_id}> · {item.action} · {discord.utils.format_dt(item.created_at, style='R')}"
            for item in incidents
        ), mention_author=False)


    # Security controls: detection and alerts are enabled explicitly per guild.
    @commands.group(name="security", invoke_without_command=True)
    async def security_prefix(self, ctx: commands.Context) -> None:
        await self.security_status_prefix(ctx)

    @security_prefix.group(name="recovery", invoke_without_command=True)
    async def security_recovery_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Usage: {ctx.clean_prefix}security recovery list [limit], "
            f"{ctx.clean_prefix}security recovery preview <snapshot_id>, "
            f"{ctx.clean_prefix}security recovery request <snapshot_id>, "
            f"{ctx.clean_prefix}security recovery confirm <token>, "
            f"or {ctx.clean_prefix}security recovery resolve <snapshot_id> <release|recovered> <RELEASE-snapshot_id|new_id>.",
            mention_author=False,
        )

    async def _security_permission(self, ctx):
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            allowed = await self._allowed(session, guild, actor, "security.manage")
        if not allowed:
            await ctx.reply("You need the Calypsa permission `security.manage`.", mention_author=False)
            return None
        return database, guild, actor

    @security_prefix.command(name="status")
    async def security_status_prefix(self, ctx: commands.Context) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, _ = auth
        async with database.session() as session:
            settings = await SecurityService(session).get_settings(guild.id)
        if settings is None:
            await ctx.reply("Security monitoring is not configured. All protections are disabled by default.", mention_author=False)
            return
        alert = f"<#{settings.alert_channel_id}>" if settings.alert_channel_id else "Not configured"
        honeypot = f"<#{settings.honeypot_channel_id}>" if settings.honeypot_channel_id else "Disabled"
        embed = discord.Embed(title="Calypsa Security Status", color=discord.Color.blurple())
        embed.add_field(name="Anti-Raid", value=f"{'Enabled' if settings.raid_enabled else 'Disabled'} · {settings.raid_join_threshold} joins / {settings.raid_window_seconds}s", inline=False)
        embed.add_field(name="Anti-Nuke", value=f"{'Enabled' if settings.anti_nuke_enabled else 'Disabled'} · {settings.nuke_action_threshold} actions / {settings.nuke_window_seconds}s", inline=False)
        embed.add_field(name="Honeypot", value=honeypot, inline=True)
        embed.add_field(name="Alert Channel", value=alert, inline=True)
        embed.set_footer(text="Detections create alerts; anti-nuke does not automatically punish administrators.")
        await ctx.reply(embed=embed, mention_author=False)

    @security_prefix.command(name="raid")
    async def security_raid_prefix(
        self, ctx: commands.Context, mode: str,
        threshold: int | None = None, window: int | None = None,
    ) -> None:
        if mode.lower() not in {"on", "off"}:
            await ctx.reply("Usage: security raid <on|off> [join_threshold] [window_seconds].", mention_author=False)
            return
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            async with database.session() as session:
                settings = await SecurityService(session).configure_raid(
                    guild.id, actor.id, enabled=mode.lower() == "on",
                    threshold=threshold, window=window,
                )
            await ctx.reply(
                f"Anti-raid {'enabled' if settings.raid_enabled else 'disabled'} · "
                f"threshold {settings.raid_join_threshold} joins / {settings.raid_window_seconds}s.",
                mention_author=False,
            )
        except SecurityError as exc:
            await ctx.reply(f"Configuration rejected: {exc}", mention_author=False)

    @security_prefix.command(name="nuke")
    async def security_nuke_prefix(
        self, ctx: commands.Context, mode: str,
        threshold: int | None = None, window: int | None = None,
    ) -> None:
        if mode.lower() not in {"on", "off"}:
            await ctx.reply("Usage: security nuke <on|off> [action_threshold] [window_seconds].", mention_author=False)
            return
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            async with database.session() as session:
                settings = await SecurityService(session).configure_anti_nuke(
                    guild.id, actor.id, enabled=mode.lower() == "on",
                    threshold=threshold, window=window,
                )
            await ctx.reply(
                f"Anti-nuke {'enabled' if settings.anti_nuke_enabled else 'disabled'} · "
                f"threshold {settings.nuke_action_threshold} actions / {settings.nuke_window_seconds}s.",
                mention_author=False,
            )
        except SecurityError as exc:
            await ctx.reply(f"Configuration rejected: {exc}", mention_author=False)

    @security_prefix.command(name="alert")
    async def security_alert_prefix(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None,
    ) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if channel is not None and not channel.permissions_for(guild.me).send_messages:
            await ctx.reply("Calypsa cannot send messages in that channel.", mention_author=False)
            return
        async with database.session() as session:
            await SecurityService(session).set_alert_channel(
                guild.id, actor.id, channel.id if channel else None
            )
        await ctx.reply(
            f"Security alerts will be sent to {channel.mention}." if channel else "Security alert delivery disabled.",
            mention_author=False,
        )

    @security_prefix.command(name="honeypot")
    async def security_honeypot_prefix(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None,
    ) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if channel is not None and not channel.permissions_for(guild.me).manage_messages:
            await ctx.reply("Calypsa needs Manage Messages in the honeypot channel.", mention_author=False)
            return
        async with database.session() as session:
            await SecurityService(session).set_honeypot_channel(
                guild.id, actor.id, channel.id if channel else None
            )
        await ctx.reply(
            f"Honeypot channel set to {channel.mention}. Non-allowlisted messages will be deleted."
            if channel else "Honeypot disabled.",
            mention_author=False,
        )

    @security_prefix.group(name="allow", invoke_without_command=True)
    async def security_allow_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Usage: `{ctx.clean_prefix}security allow add <member> [reason]` or "
            f"`{ctx.clean_prefix}security allow remove <member>`.",
            mention_author=False,
        )

    @security_allow_prefix.command(name="add")
    async def security_allow_add_prefix(
        self, ctx: commands.Context, target: discord.Member, *, reason: str = "Trusted member",
    ) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if target.bot or target.id == guild.owner_id:
            await ctx.reply("Bots and the server owner do not need an allowlist entry.", mention_author=False)
            return
        try:
            async with database.session() as session:
                await SecurityService(session).add_allowlist(guild.id, target.id, actor.id, reason)
            await ctx.reply(f"Added {target.mention} to the security allowlist.", mention_author=False)
        except SecurityError as exc:
            await ctx.reply(f"Allowlist update rejected: {exc}", mention_author=False)

    @security_allow_prefix.command(name="remove")
    async def security_allow_remove_prefix(
        self, ctx: commands.Context, target: discord.Member,
    ) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            removed = await SecurityService(session).remove_allowlist(guild.id, target.id, actor.id)
        await ctx.reply(
            f"Removed {target.mention} from the security allowlist." if removed
            else "That member was not on the security allowlist.",
            mention_author=False,
        )

    @security_prefix.command(name="incidents")
    async def security_incidents_prefix(
        self, ctx: commands.Context, limit: int = 10,
    ) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, _ = auth
        try:
            async with database.session() as session:
                incidents = await SecurityService(session).recent_incidents(guild.id, limit)
        except SecurityError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if not incidents:
            await ctx.reply("No security incidents have been recorded.", mention_author=False)
            return
        lines = []
        for item in incidents:
            actor = f"<@{item.actor_id}>" if item.actor_id else "System"
            target = f" · target <@{item.target_id}>" if item.target_id else ""
            lines.append(f"**#{item.id} {item.event_type}** · {actor}{target} · {discord.utils.format_dt(item.created_at, style='R')}")
        await ctx.reply("\n".join(lines), mention_author=False)


    @security_recovery_prefix.command(name="list")
    async def security_recovery_list_prefix(self, ctx: commands.Context, limit: int = 10) -> None:
        if not 1 <= limit <= 25:
            await ctx.reply("Limit must be between 1 and 25.", mention_author=False)
            return
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, _ = auth
        try:
            async with database.session() as session:
                snapshots = await StructureRecoveryService(session).recent(guild.id, limit)
        except StructureRecoveryError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if not snapshots:
            await ctx.reply("No recoverable deleted-structure snapshots are available.", mention_author=False)
            return
        lines = []
        for item in snapshots:
            name = str(item.payload.get("name", "unnamed"))
            actor = f"<@{item.actor_id}>" if item.actor_id else "Unknown/system"
            lines.append(
                f"**Snapshot #{item.id}** · {item.structure_type} · {name} "
                f"(old ID {item.structure_id}) · status {item.status} · deleted by {actor} · "
                f"{discord.utils.format_dt(item.created_at, style='R')}"
            )
        await ctx.reply("\n".join(lines)[:1900], mention_author=False)

    @security_recovery_prefix.command(name="preview")
    async def security_recovery_preview_prefix(self, ctx: commands.Context, snapshot_id: int) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            async with database.session() as session:
                preview = await StructureRecoveryService(session).preview(guild.id, snapshot_id)
            warnings = validate_recovery_preconditions(guild, actor, preview)
        except StructureRecoveryError as exc:
            await ctx.reply(f"Recovery preview rejected: {exc}", mention_author=False)
            return
        payload = preview["payload"]
        name = payload.get("name", "unnamed")
        warning_text = "\n".join(f"• {item}" for item in warnings) if warnings else "No missing role/category references detected."
        await ctx.reply(
            f"**Recovery preview #{snapshot_id}** · {preview['structure_type']} · {name} "
            f"(old ID {preview['structure_id']}). No changes have been made.\n{warning_text}",
            mention_author=False,
        )

    @security_recovery_prefix.command(name="resolve")
    async def security_recovery_resolve_prefix(
        self, ctx: commands.Context, snapshot_id: int, resolution: str, value: str,
    ) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            async with database.session() as session:
                service = StructureRecoveryService(session)
                snapshot = await service.get_recovering_snapshot(guild.id, snapshot_id)
                if resolution.strip().lower() == "recovered":
                    if not value.isdigit() or int(value) <= 0:
                        raise StructureRecoveryError("Provide the new resource ID when marking recovered.")
                    new_structure_id, confirmation = int(value), None
                else:
                    new_structure_id, confirmation = None, value
                resolved_id = validate_recovery_resolution(
                    guild, snapshot, resolution=resolution,
                    new_structure_id=new_structure_id, confirmation=confirmation,
                )
                result = await service.resolve_recovery_state(
                    guild.id, snapshot_id, actor.id, resolution=resolution,
                    new_structure_id=resolved_id,
                )
        except StructureRecoveryError as exc:
            await ctx.reply(f"Recovery state resolution rejected: {exc}", mention_author=False)
            return
        if result.status == "recovered":
            await ctx.reply(f"Snapshot #{snapshot_id} marked recovered using resource ID {resolved_id}.", mention_author=False)
        else:
            await ctx.reply(f"Snapshot #{snapshot_id} released for a new recovery request.", mention_author=False)

    @security_recovery_prefix.command(name="confirm")
    async def security_recovery_confirm_prefix(self, ctx: commands.Context, token: str) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            async with database.session() as session:
                service = StructureRecoveryService(session)
                snapshot, _ = await service.inspect_request(guild.id, actor.id, token)
                preview = await service.preview(guild.id, snapshot.id)
                warnings = validate_recovery_preconditions(guild, actor, preview)
                snapshot = await service.consume_request(guild.id, actor.id, token)
        except StructureRecoveryError as exc:
            await ctx.reply(f"Recovery confirmation rejected: {exc}", mention_author=False)
            return
        reason = f"Calypsa structure recovery snapshot #{snapshot.id} requested by {actor.id}"
        try:
            restored, restore_warnings = await restore_structure_snapshot(guild, snapshot, reason=reason)
        except Exception as exc:
            outcome_unknown = recovery_outcome_is_ambiguous(exc)
            async with database.session() as session:
                await StructureRecoveryService(session).record_failure(
                    guild.id, snapshot.id, actor.id, str(exc),
                    outcome_unknown=outcome_unknown,
                )
            if outcome_unknown:
                await ctx.reply(
                    "Discord did not confirm whether the structure was recreated. "
                    "The snapshot remains locked for recovery; do not request it again. "
                    "An administrator must inspect the server and reconcile the snapshot. "
                    f"Diagnostic: {type(exc).__name__}.",
                    mention_author=False,
                )
            else:
                await ctx.reply(
                    "Discord rejected the recovery before creating the structure. "
                    "The snapshot is available for a new authorization request.",
                    mention_author=False,
                )
            return
        combined_warnings = warnings + restore_warnings
        try:
            async with database.session() as session:
                await StructureRecoveryService(session).mark_recovered(
                    guild.id, snapshot.id, actor.id, restored.id, warnings=combined_warnings,
                )
        except Exception:
            log.exception("Structure snapshot %s was recreated but recovery finalization failed.", snapshot.id)
            await ctx.reply(
                f"The structure was recreated as {restored.id}, but recovery tracking could not be finalized. "
                "Do not retry this snapshot; an administrator must reconcile its recovery state.",
                mention_author=False,
            )
            return
        warning_text = "\n".join(f"• {item}" for item in combined_warnings) if combined_warnings else "All supported saved settings were restored."
        await ctx.reply(
            f"Structure snapshot #{snapshot.id} restored successfully as {restored.mention}.\n{warning_text}",
            mention_author=False,
        )

    @security_recovery_prefix.command(name="request")
    async def security_recovery_request_prefix(self, ctx: commands.Context, snapshot_id: int) -> None:
        auth = await self._security_permission(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            async with database.session() as session:
                service = StructureRecoveryService(session)
                preview = await service.preview(guild.id, snapshot_id)
                warnings = validate_recovery_preconditions(guild, actor, preview)
                token, expires_at = await service.create_request(guild.id, snapshot_id, actor.id)
            warning_text = "\n".join(f"• {item}" for item in warnings) if warnings else "No missing role/category references detected."
            try:
                await actor.send(
                    f"Structure recovery authorization for snapshot #{snapshot_id}.\n"
                    f"Token: {token}\nExpires: {discord.utils.format_dt(expires_at, style='R')}.\n"
                    f"Run {ctx.clean_prefix}security recovery confirm {token} after reviewing the preview.\n"
                    f"{warning_text}"
                )
            except discord.Forbidden:
                async with database.session() as session:
                    await StructureRecoveryService(session).cancel_request(guild.id, actor.id, token)
                await ctx.reply("I could not DM you the authorization token; the request was cancelled.", mention_author=False)
                return
            await ctx.reply("A one-time recovery authorization was sent to your DMs. No server changes have been made.", mention_author=False)
        except StructureRecoveryError as exc:
            await ctx.reply(f"Recovery request rejected: {exc}", mention_author=False)


    # Discord role lifecycle management.
    @commands.group(name="roles", invoke_without_command=True)
    async def roles_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Usage: {ctx.clean_prefix}roles autorole <role|off>, "
            f"{ctx.clean_prefix}roles reaction add <message_id> <emoji> <role>, "
            f"{ctx.clean_prefix}roles reaction remove <message_id> <emoji>, "
            f"{ctx.clean_prefix}roles persist add <member> <role>, "
            f"{ctx.clean_prefix}roles persist remove <member> <role>, "
            f"{ctx.clean_prefix}roles persist list [member], "
            f"{ctx.clean_prefix}roles temp <member> <role> <minutes>, "
            f"or {ctx.clean_prefix}roles snapshots <enable|disable|status|clear <member_id>>.",
            mention_author=False,
        )


    @roles_prefix.group(name="snapshots", invoke_without_command=True)
    async def roles_snapshots_prefix(self, ctx: commands.Context) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, _actor = auth
        async with database.session() as session:
            service = RoleLifecycleService(session)
            settings = await service.get_persistent_role_settings(guild.id)
            count = await service.persistent_role_snapshot_count(guild.id)
        enabled = bool(settings and settings.enabled)
        await ctx.reply(
            f"Persistent roles are {'enabled' if enabled else 'disabled'}. "
            f"Stored member snapshots: {count}. "
            f"Use {ctx.clean_prefix}roles snapshots enable or disable to change the setting.",
            mention_author=False,
        )

    @roles_snapshots_prefix.command(name="status")
    async def roles_persist_status_prefix(self, ctx: commands.Context) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, _actor = auth
        async with database.session() as session:
            service = RoleLifecycleService(session)
            settings = await service.get_persistent_role_settings(guild.id)
            count = await service.persistent_role_snapshot_count(guild.id)
        enabled = bool(settings and settings.enabled)
        await ctx.reply(
            f"Persistent roles are {'enabled' if enabled else 'disabled'}. Stored member snapshots: {count}.",
            mention_author=False,
        )

    @roles_snapshots_prefix.command(name="enable")
    async def roles_persist_enable_prefix(self, ctx: commands.Context) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            await RoleLifecycleService(session).configure_persistent_roles(
                guild.id, actor.id, enabled=True,
            )
        await ctx.reply(
            "Persistent roles enabled. Safe member roles will be captured when members leave and restored when they rejoin.",
            mention_author=False,
        )

    @roles_snapshots_prefix.command(name="disable")
    async def roles_persist_disable_prefix(self, ctx: commands.Context) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            await RoleLifecycleService(session).configure_persistent_roles(
                guild.id, actor.id, enabled=False,
            )
        await ctx.reply(
            "Persistent roles disabled. Existing snapshots are retained until restored or explicitly cleared.",
            mention_author=False,
        )

    @roles_snapshots_prefix.command(name="clear")
    async def roles_persist_clear_prefix(self, ctx: commands.Context, member_id: str) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            target_id = int(member_id)
            async with database.session() as session:
                removed = await RoleLifecycleService(session).clear_persistent_member_roles(
                    guild.id, target_id, actor.id,
                )
        except (ValueError, RoleLifecycleError):
            await ctx.reply("Member ID must be a positive numeric Discord ID.", mention_author=False)
            return
        await ctx.reply(
            "Persistent role snapshot cleared." if removed else "No persistent role snapshot was found for that member.",
            mention_author=False,
        )

    async def _role_lifecycle_auth(self, ctx):
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            allowed = await self._allowed(session, guild, actor, "roles.manage")
        if not allowed:
            await ctx.reply("You need the Calypsa permission roles.manage.", mention_author=False)
            return None
        if not guild.me or not guild.me.guild_permissions.manage_roles:
            await ctx.reply("Calypsa needs the Manage Roles permission.", mention_author=False)
            return None
        return database, guild, actor

    def _validate_lifecycle_role(self, guild, role):
        if role.guild.id != guild.id or role.is_default() or role.managed:
            raise RoleLifecycleError("Choose a normal, unmanaged role from this server.")
        if guild.me is None or role >= guild.me.top_role:
            raise RoleLifecycleError("The role must be below Calypsa's highest role.")

    @roles_prefix.command(name="autorole")
    async def roles_autorole_prefix(self, ctx: commands.Context, role: discord.Role | None = None) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if role is None:
            async with database.session() as session:
                removed = await RoleLifecycleService(session).clear_autorole(guild.id, actor.id)
            await ctx.reply("Autorole disabled." if removed else "No autorole is configured.", mention_author=False)
            return
        try:
            self._validate_lifecycle_role(guild, role)
            async with database.session() as session:
                await RoleLifecycleService(session).set_autorole(guild.id, role.id, actor.id)
        except RoleLifecycleError as exc:
            await ctx.reply(f"Configuration rejected: {exc}", mention_author=False)
            return
        await ctx.reply(f"New human members will receive {role.mention}.", mention_author=False)

    @roles_prefix.group(name="persist", invoke_without_command=True)
    async def roles_persist_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Usage: {ctx.clean_prefix}roles persist add <member> <role>, "
            f"{ctx.clean_prefix}roles persist remove <member> <role>, "
            f"or {ctx.clean_prefix}roles persist list [member].",
            mention_author=False,
        )

    @roles_persist_prefix.command(name="add")
    async def roles_persist_add_prefix(
        self, ctx: commands.Context, target: discord.Member, role: discord.Role,
    ) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if target.guild.id != guild.id:
            await ctx.reply("Choose a member from this server.", mention_author=False)
            return
        try:
            self._validate_lifecycle_role(guild, role)
            if actor.id != guild.owner_id and role >= actor.top_role:
                await ctx.reply("You cannot persist a role equal to or higher than your highest role.", mention_author=False)
                return
            async with database.session() as session:
                await RoleLifecycleService(session).add_persisted_role(guild.id, target.id, role.id, actor.id)
            await ctx.reply(f"{role.mention} will be restored for {target.mention} when they rejoin this server.", mention_author=False)
        except RoleLifecycleError as exc:
            await ctx.reply(f"Persistent role configuration rejected: {exc}", mention_author=False)

    @roles_persist_prefix.command(name="remove")
    async def roles_persist_remove_prefix(
        self, ctx: commands.Context, target: discord.Member, role: discord.Role,
    ) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if target.guild.id != guild.id:
            await ctx.reply("Choose a member from this server.", mention_author=False)
            return
        try:
            self._validate_lifecycle_role(guild, role)
            async with database.session() as session:
                removed = await RoleLifecycleService(session).remove_persisted_role(guild.id, target.id, role.id, actor.id)
            await ctx.reply("Persistent role removed." if removed else "That persistent role mapping was not found.", mention_author=False)
        except RoleLifecycleError as exc:
            await ctx.reply(f"Persistent role removal rejected: {exc}", mention_author=False)

    @roles_persist_prefix.command(name="list")
    async def roles_persist_list_prefix(
        self, ctx: commands.Context, target: discord.Member | None = None,
    ) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, _actor = auth
        target = target or ctx.author
        if not isinstance(target, discord.Member) or target.guild.id != guild.id:
            await ctx.reply("Choose a member from this server.", mention_author=False)
            return
        async with database.session() as session:
            records = await RoleLifecycleService(session).list_persisted_roles(guild.id, target.id, limit=100)
        if not records:
            await ctx.reply(f"No persistent roles are configured for {target.mention}.", mention_author=False)
            return
        role_mentions = [guild.get_role(row.role_id).mention if guild.get_role(row.role_id) else f"Unknown role `{row.role_id}`" for row in records]
        await ctx.reply(f"Persistent roles for {target.mention}: " + ", ".join(role_mentions), mention_author=False)
    @roles_prefix.group(name="reaction", invoke_without_command=True)
    async def roles_reaction_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Usage: {ctx.clean_prefix}roles reaction add <message_id> <emoji> <role> "
            f"or {ctx.clean_prefix}roles reaction remove <message_id> <emoji>.",
            mention_author=False,
        )

    @roles_reaction_prefix.command(name="add")
    async def roles_reaction_add_prefix(
        self, ctx: commands.Context, message_id: int, emoji: str, role: discord.Role,
    ) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        try:
            self._validate_lifecycle_role(guild, role)
            message = await ctx.channel.fetch_message(message_id)
            if message.guild is None or message.guild.id != guild.id:
                raise RoleLifecycleError("The message must belong to this server.")
            # Refuse panel/legacy message conflicts before adding a visible
            # bot reaction. The service rechecks under the same lock on write.
            async with database.session() as session:
                await RoleLifecycleService(session).validate_legacy_reaction_target(
                    guild.id, message.id,
                )
            await message.add_reaction(emoji)
            async with database.session() as session:
                await RoleLifecycleService(session).add_reaction_role(
                    guild.id, message.channel.id, message.id, emoji, role.id, actor.id
                )
        except (RoleLifecycleError, discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError) as exc:
            await ctx.reply(f"Reaction role setup failed: {exc}", mention_author=False)
            return
        await ctx.reply(f"Reaction {emoji} now grants {role.mention}.", mention_author=False)

    @roles_reaction_prefix.command(name="remove")
    async def roles_reaction_remove_prefix(
        self, ctx: commands.Context, message_id: int, emoji: str,
    ) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            removed = await RoleLifecycleService(session).remove_reaction_role(guild.id, message_id, emoji, actor.id)
        await ctx.reply("Reaction role mapping removed." if removed else "Reaction role mapping not found.", mention_author=False)

    @roles_prefix.command(name="temp")
    async def roles_temp_prefix(
        self, ctx: commands.Context, target: discord.Member, role: discord.Role, minutes: int,
    ) -> None:
        auth = await self._role_lifecycle_auth(ctx)
        if auth is None:
            return
        database, guild, actor = auth
        if target.bot or target.id == guild.owner_id:
            await ctx.reply("Temporary roles cannot be assigned to bots or the server owner.", mention_author=False)
            return
        if not 1 <= minutes <= 43200:
            await ctx.reply("Duration must be between 1 and 43,200 minutes (30 days).", mention_author=False)
            return
        try:
            self._validate_lifecycle_role(guild, role)
            if actor.id != guild.owner_id and role >= actor.top_role:
                await ctx.reply("You cannot assign a role equal to or higher than your highest role.", mention_author=False)
                return
            async with database.session() as session:
                service = RoleLifecycleService(session)
                previous_expiry, previous_granted_by = await service.prepare_temporary_role_grant(
                    guild.id, target.id, role.id,
                )
                if not temporary_role_grant_is_safe(
                    already_has_role=(role in target.roles),
                    existing_expiry=previous_expiry,
                ):
                    raise RoleLifecycleError(
                        "Member already has this role without a tracked temporary expiry; "
                        "refusing to schedule its removal."
                    )
                record = await service.grant_temporary_role(
                    guild.id, target.id, role.id, actor.id, timedelta(minutes=minutes)
                )
            try:
                await target.add_roles(role, reason=f"Temporary role granted by {actor} for {minutes} minutes")
            except (discord.Forbidden, discord.HTTPException) as exc:
                if not discord_role_outcome_is_ambiguous(exc):
                    async with database.session() as session:
                        await RoleLifecycleService(session).cancel_temporary_role_grant(
                            record.id, expected_expires_at=record.expires_at,
                            previous_expires_at=previous_expiry,
                            previous_granted_by=previous_granted_by,
                        )
                raise
        except (RoleLifecycleError, discord.Forbidden, discord.HTTPException) as exc:
            if isinstance(exc, discord.HTTPException) and discord_role_outcome_is_ambiguous(exc):
                await ctx.reply(
                    "Discord's response was inconclusive. Calypsa kept the temporary-role expiry "
                    "record so any role that may have been applied can still be removed automatically.",
                    mention_author=False,
                )
            else:
                await ctx.reply(f"Temporary role assignment failed: {exc}", mention_author=False)
            return
        await ctx.reply(
            f"Granted {role.mention} to {target.mention} until "
            f"{discord.utils.format_dt(record.expires_at, style='R')}.",
            mention_author=False,
        )


    # Community utilities: polls, suggestions, reports and persistent AFK status.
    @commands.group(name="community", invoke_without_command=True)
    async def community_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Usage: {ctx.clean_prefix}community config suggestions #channel | "
            f"{ctx.clean_prefix}community config reports #channel | "
            f"{ctx.clean_prefix}community review <suggestion_id> <approved|rejected|considering>.",
            mention_author=False,
        )

    async def _community_allowed(self, ctx, permission: str):
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            allowed = await self._allowed(session, guild, actor, permission)
        if not allowed:
            await ctx.reply(f"You need the Calypsa permission {permission}.", mention_author=False)
            return None
        return database, guild, actor

    @community_prefix.group(name="config", invoke_without_command=True)
    async def community_config_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(
            f"Use {ctx.clean_prefix}community config suggestions #channel "
            f"or {ctx.clean_prefix}community config reports #channel.",
            mention_author=False,
        )

    @community_config_prefix.command(name="suggestions")
    async def community_config_suggestions_prefix(
        self, ctx: commands.Context, channel: discord.TextChannel,
    ) -> None:
        auth = await self._community_allowed(ctx, "community.manage")
        if auth is None:
            return
        database, guild, actor = auth
        if channel.guild.id != guild.id:
            await ctx.reply("Choose a text channel from this server.", mention_author=False)
            return
        async with database.session() as session:
            await CommunityService(session).configure_channel(
                guild.id, actor.id, suggestions=channel.id
            )
        await ctx.reply(f"Suggestion destination set to {channel.mention}.", mention_author=False)

    @community_config_prefix.command(name="reports")
    async def community_config_reports_prefix(
        self, ctx: commands.Context, channel: discord.TextChannel,
    ) -> None:
        auth = await self._community_allowed(ctx, "community.manage")
        if auth is None:
            return
        database, guild, actor = auth
        if channel.guild.id != guild.id:
            await ctx.reply("Choose a text channel from this server.", mention_author=False)
            return
        async with database.session() as session:
            await CommunityService(session).configure_channel(guild.id, actor.id, reports=channel.id)
        await ctx.reply(f"Report destination set to {channel.mention}.", mention_author=False)

    @commands.command(name="suggest", aliases=["suggestion"])
    async def suggest_prefix(self, ctx: commands.Context, *, content: str) -> None:
        auth = await self._community_allowed(ctx, "community.suggest")
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            settings = await CommunityService(session).settings(guild.id)
        channel = guild.get_channel(settings.suggestion_channel_id) if settings and settings.suggestion_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            await ctx.reply("Suggestions are not configured for this server yet.", mention_author=False)
            return
        embed = discord.Embed(
            title="New Community Suggestion", description=discord.utils.escape_mentions(content[:1500]),
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Submitted by", value=f"{actor.mention} ({actor.id})", inline=False)
        embed.set_footer(text="Pending review")
        try:
            posted = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            async with database.session() as session:
                item = await CommunityService(session).create_suggestion(
                    guild.id, actor.id, channel.id, posted.id, content
                )
            embed.set_footer(text=f"Suggestion #{item.id} · Pending review")
            await posted.edit(embed=embed)
        except Exception:
            log.exception("Could not publish community suggestion in guild %s.", guild.id)
            await ctx.reply("The suggestion could not be submitted. Please try again later.", mention_author=False)
            return
        await ctx.reply(f"Suggestion **#{item.id}** submitted for staff review.", mention_author=False)

    @community_prefix.command(name="review")
    async def community_review_prefix(
        self, ctx: commands.Context, suggestion_id: int, status: str,
    ) -> None:
        auth = await self._community_allowed(ctx, "community.manage")
        if auth is None:
            return
        database, guild, actor = auth
        status = status.lower()
        try:
            async with database.session() as session:
                item = await CommunityService(session).review_suggestion(
                    guild.id, suggestion_id, actor.id, status
                )
        except ValueError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if item is None:
            await ctx.reply("Suggestion not found.", mention_author=False)
            return
        channel = guild.get_channel(item.channel_id)
        if isinstance(channel, discord.TextChannel):
            try:
                message = await channel.fetch_message(item.message_id)
                embed = message.embeds[0] if message.embeds else discord.Embed(
                    title=f"Suggestion #{item.id}", description=item.content
                )
                embed.color = {
                    "approved": discord.Color.green(),
                    "rejected": discord.Color.red(),
                    "considering": discord.Color.gold(),
                }[status]
                embed.set_footer(text=f"Status: {status.title()} · Reviewed by {actor}")
                await message.edit(embed=embed)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                log.warning("Could not update suggestion message %s.", item.message_id)
        await ctx.reply(f"Suggestion **#{item.id}** marked **{status}**.", mention_author=False)

    @commands.command(name="report")
    async def report_prefix(
        self, ctx: commands.Context, target: discord.Member, *, reason: str,
    ) -> None:
        auth = await self._community_allowed(ctx, "community.report")
        if auth is None:
            return
        database, guild, actor = auth
        if target.bot or target.id == actor.id:
            await ctx.reply("You cannot report yourself or a bot account.", mention_author=False)
            return
        async with database.session() as session:
            settings = await CommunityService(session).settings(guild.id)
        channel = guild.get_channel(settings.report_channel_id) if settings and settings.report_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            await ctx.reply("Member reports are not configured for this server yet.", mention_author=False)
            return
        embed = discord.Embed(title="Member Report", description=discord.utils.escape_mentions(reason[:1000]),
                              color=discord.Color.orange())
        embed.add_field(name="Reporter", value=f"{actor.mention} ({actor.id})", inline=True)
        embed.add_field(name="Reported member", value=f"{target.mention} ({target.id})", inline=True)
        embed.add_field(name="Source channel", value=ctx.channel.mention, inline=False)
        posted = None
        try:
            posted = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            async with database.session() as session:
                item = await CommunityService(session).create_report(
                    guild.id, actor.id, target.id, channel.id, posted.id, reason
                )
        except Exception:
            log.exception("Could not persist member report in guild %s.", guild.id)
            if posted is not None:
                failed_embed = discord.Embed.from_dict(embed.to_dict())
                failed_embed.set_footer(text="Not recorded · Please disregard")
                try:
                    await posted.edit(embed=failed_embed)
                except discord.HTTPException:
                    log.warning("Unrecorded report message in channel %s could not be marked.", channel.id)
            await ctx.reply("The report could not be recorded. Please try again later.", mention_author=False)
            return

        embed.set_footer(text=f"Report #{item.id} · Open")
        try:
            await posted.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("Report #%s was saved but its staff message footer could not be updated.", item.id)
            await ctx.reply(
                f"Your report **#{item.id}** was recorded, but the staff message status could not be updated.",
                mention_author=False,
            )
            return
        await ctx.reply(f"Your report **#{item.id}** was sent to the staff team.", mention_author=False)

    @commands.command(
        name="report-resolve",
        help="Resolve a staff member report and update its staff message (requires community.manage).",
    )
    async def report_resolve_prefix(self, ctx: commands.Context, report_id: int) -> None:
        auth = await self._community_allowed(ctx, "community.manage")
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            item = await CommunityService(session).resolve_report(guild.id, report_id, actor.id)
        if item is None:
            await ctx.reply("Report not found.", mention_author=False)
            return

        channel = guild.get_channel(item.channel_id)
        message_updated = False
        if isinstance(channel, discord.TextChannel):
            try:
                message = await channel.fetch_message(item.message_id)
                if message.embeds:
                    embeds = [discord.Embed.from_dict(existing.to_dict()) for existing in message.embeds]
                    resolver = guild.get_member(item.resolved_by) if item.resolved_by else None
                    if resolver is not None:
                        resolver_label = resolver.display_name
                    elif item.resolved_by is not None:
                        resolver_label = f"staff {item.resolved_by}"
                    else:
                        resolver_label = "unknown staff"
                    embeds[0].set_footer(text=f"Report #{item.id} · Resolved by {resolver_label}")
                    await message.edit(embeds=embeds, allowed_mentions=discord.AllowedMentions.none())
                    message_updated = True
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                log.warning("Report #%s was resolved but its staff message could not be updated.", item.id)
        response = f"Report **#{item.id}** is resolved."
        if not message_updated:
            response = f"Report **#{item.id}** is resolved in Calypsa, but its staff message could not be updated. The report state and audit record are saved."
        await ctx.reply(response, mention_author=False)

    @commands.command(name="poll")
    async def poll_prefix(self, ctx: commands.Context, duration_minutes: int, *, specification: str) -> None:
        auth = await self._community_allowed(ctx, "community.poll")
        if auth is None:
            return
        database, guild, actor = auth
        parts = [part.strip() for part in specification.split("|")]
        if len(parts) < 3 or len(parts) > 11:
            await ctx.reply(
                f"Use {ctx.clean_prefix}poll <duration_minutes> <question> | <option 1> | <option 2> "
                f"(2–10 options; duration 1–10,080 minutes).",
                mention_author=False,
            )
            return
        question, options = parts[0], parts[1:]
        if not 1 <= duration_minutes <= 10080:
            await ctx.reply("Poll duration must be between 1 minute and 10,080 minutes (7 days).", mention_author=False)
            return
        if any(not option or len(option) > 80 for option in options) or len(question) > 250:
            await ctx.reply("The question must be at most 250 characters and each option 1–80 characters.", mention_author=False)
            return
        labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        embed = discord.Embed(title=question, color=discord.Color.blurple())
        embed.description = "\n".join(
            f"{labels[i]} {discord.utils.escape_markdown(option)}"
            for i, option in enumerate(options)
        )
        ends_at = datetime.now(UTC) + timedelta(minutes=duration_minutes)
        embed.set_footer(text=f"Poll by {actor} · Ends")
        embed.timestamp = ends_at
        message = None
        try:
            message = await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            for emoji in labels[:len(options)]:
                await message.add_reaction(emoji)
            async with database.session() as session:
                item = await CommunityService(session).create_poll(
                    guild.id, ctx.channel.id, message.id, actor.id, question, options,
                    timedelta(minutes=duration_minutes),
                )
        except asyncio.CancelledError:
            if message is not None:
                try:
                    await asyncio.shield(
                        mark_unconfirmed_poll_message(message, embed, channel_id=ctx.channel.id)
                    )
                except asyncio.CancelledError:
                    log.warning(
                        "Poll message compensation was cancelled while preserving the original cancellation in channel %s.",
                        ctx.channel.id,
                    )
                except Exception:
                    log.exception("Could not mark an unconfirmed poll message in channel %s.", ctx.channel.id)
            raise
        except Exception:
            log.exception("Could not persist poll in guild %s.", guild.id)
            if message is not None:
                await mark_unconfirmed_poll_message(message, embed, channel_id=ctx.channel.id)
            await ctx.reply(
                "Poll creation could not be confirmed. Check the channel before retrying.",
                mention_author=False,
            )
            return
        embed.set_footer(text=f"Poll #{item.id} · Poll by {actor} · Ends")
        try:
            await message.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("Poll #%s was saved but its initial footer could not be updated.", item.id)
            await ctx.reply(
                f"Poll **#{item.id}** was recorded, but its message footer could not be updated.",
                mention_author=False,
            )
            return
        await ctx.reply(
            f"Poll **#{item.id}** created. It ends {discord.utils.format_dt(item.ends_at, style='R')}.",
            mention_author=False,
        )

    @commands.command(name="poll-results")
    async def poll_results_prefix(self, ctx: commands.Context, poll_id: int) -> None:
        database, guild, _ = self._database(ctx)
        async with database.session() as session:
            item = await CommunityService(session).poll(guild.id, poll_id)
        if item is None:
            await ctx.reply("Poll not found.", mention_author=False)
            return
        labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        if item.final_results is not None:
            lines = [f"{labels[i]} **{option}** — {item.final_results[i]} vote(s)" for i, option in enumerate(item.options)]
            await ctx.reply(f"**Poll #{item.id} · Closed · Frozen results**\n" + "\n".join(lines), mention_author=False)
            return
        channel = guild.get_channel(item.channel_id)
        if not isinstance(channel, discord.TextChannel):
            await ctx.reply("The poll channel is unavailable.", mention_author=False)
            return
        try:
            message = await channel.fetch_message(item.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            await ctx.reply("The poll message is unavailable.", mention_author=False)
            return
        counts = {str(reaction.emoji): max(0, reaction.count - 1) for reaction in message.reactions}
        lines = [f"{labels[i]} **{option}** — {counts.get(labels[i], 0)} vote(s)" for i, option in enumerate(item.options)]
        state = "Ended" if item.ends_at <= datetime.now(UTC) else "Open"
        await ctx.reply(f"**Poll #{item.id} · {state}**\n" + "\n".join(lines), mention_author=False)

    @commands.command(name="poll-close", help="Freeze a reaction poll and preserve its final vote totals. Requires Calypsa permission: community.poll.")
    async def poll_close_prefix(self, ctx: commands.Context, poll_id: int) -> None:
        auth = await self._community_allowed(ctx, "community.poll")
        if auth is None:
            return
        database, guild, actor = auth
        async with database.session() as session:
            item = await CommunityService(session).poll(guild.id, poll_id)
        if item is None:
            await ctx.reply("Poll not found.", mention_author=False)
            return
        if item.final_results is not None:
            await ctx.reply(f"Poll **#{item.id}** is already closed; frozen results are unchanged.", mention_author=False)
            return
        channel = guild.get_channel(item.channel_id)
        if not isinstance(channel, discord.TextChannel):
            await ctx.reply("The poll channel is unavailable.", mention_author=False)
            return
        try:
            message = await channel.fetch_message(item.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            await ctx.reply("The poll message is unavailable; the poll was not closed.", mention_author=False)
            return
        labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        counts = [max(0, next((reaction.count - 1 for reaction in message.reactions if str(reaction.emoji) == labels[i]), 0)) for i in range(len(item.options))]
        try:
            async with database.session() as session:
                closed = await CommunityService(session).close_poll(guild.id, poll_id, actor.id, counts)
        except Exception:
            log.exception("Could not persist closure for poll #%s in guild %s.", poll_id, guild.id)
            await ctx.reply(
                "Poll closure could not be confirmed. Check the poll's frozen results before retrying.",
                mention_author=False,
            )
            return
        if closed is None:
            await ctx.reply("Poll not found.", mention_author=False)
            return
        if closed.final_results != counts:
            await ctx.reply(f"Poll **#{closed.id}** was already closed; existing frozen results were preserved.", mention_author=False)
            return
        message_updated = False
        reactions_cleared = False
        resolver = guild.get_member(closed.closed_by) if closed.closed_by else None
        resolver_label = (
            resolver.display_name
            if resolver is not None
            else (f"staff {closed.closed_by}" if closed.closed_by is not None else "unknown staff")
        )
        embeds = build_closed_poll_embeds(message, closed, resolver_label=resolver_label)
        if embeds is not None:
            try:
                await message.edit(embeds=embeds, allowed_mentions=discord.AllowedMentions.none())
                message_updated = True
            except Exception:
                log.exception("Poll #%s was closed but its message embed could not be updated.", closed.id)
        try:
            await message.clear_reactions()
            reactions_cleared = True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Poll #%s was closed but reactions could not be cleared.", closed.id)
        response = f"Poll **#{closed.id}** closed and vote totals frozen."
        if not message_updated:
            response += " The poll message could not be updated."
        if not reactions_cleared:
            response += " Reactions could not be cleared."
        await ctx.reply(response, mention_author=False)

    @commands.command(name="afk")
    async def afk_prefix(self, ctx: commands.Context, *, reason: str = "AFK") -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            item = await CommunityService(session).set_afk(guild.id, actor.id, reason)
        await ctx.reply(f"You are now AFK: **{discord.utils.escape_markdown(item.reason)}**", mention_author=False)


    # Giveaway and ticket workflows
    @commands.group(name="giveaway", invoke_without_command=True)
    async def giveaway_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: `{ctx.clean_prefix}giveaway start <minutes> <winners> <prize>` | `giveaway reroll <id>`")

    @giveaway_prefix.command(name="start")
    async def giveaway_start_prefix(self, ctx: commands.Context, minutes: int, winners: int, *, prize: str) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
        if not 1 <= minutes <= 43200 or not 1 <= winners <= 10 or not prize.strip() or len(prize) > 200:
            await ctx.reply("Use 1–43,200 minutes, 1–10 winners and a prize of 1–200 characters.", mention_author=False)
            return
        ends = datetime.now(UTC) + timedelta(minutes=minutes)
        embed = discord.Embed(title="🎉 Giveaway", description=f"**Prize:** {discord.utils.escape_markdown(prize)}\nReact with 🎉 to enter!\n**Winners:** {winners}", color=discord.Color.gold(), timestamp=ends)
        embed.set_footer(text=f"Hosted by {actor} · Ends")
        try:
            message = await ctx.send(embed=embed)
            await message.add_reaction("🎉")
            async with database.session() as session:
                item = await CommunityWorkflowService(session).create_giveaway(
                    guild.id, ctx.channel.id, message.id, actor.id, prize, winners, timedelta(minutes=minutes))
        except Exception:
            log.exception("Giveaway creation failed in guild %s.", guild.id)
            await ctx.reply("The giveaway could not be created. Please try again.", mention_author=False)
            return
        await ctx.reply(f"Giveaway **#{item.id}** created. It ends {discord.utils.format_dt(item.ends_at, style='R')}.", mention_author=False)

    @giveaway_prefix.command(name="reroll")
    async def giveaway_reroll_prefix(self, ctx: commands.Context, giveaway_id: int) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            service = CommunityWorkflowService(session)
            item = await service.giveaway(guild.id, giveaway_id)
            if item is None or item.ended_at is None:
                await ctx.reply("Completed giveaway not found.", mention_author=False)
                return
            previous_winners = list(item.winners or [])
            winners = await service.draw(item, reroll=True)
            winner_history = list(item.winners or [])
        if not winners:
            await ctx.reply("No eligible entrants remain for a reroll.", mention_author=False)
            return
        audit_event = getattr(self.bot, "_audit_event", None)
        if callable(audit_event):
            await audit_event(
                guild, "giveaway_rerolled", actor_id=actor.id,
                channel_id=ctx.channel.id if ctx.channel is not None else None,
                resource_type="community_giveaway", resource_id=giveaway_id,
                details={
                    "giveaway_id": giveaway_id,
                    "previous_winners": previous_winners,
                    "new_winners": winners,
                    "winner_history": winner_history,
                },
            )
        await ctx.send(f"🎉 New winner(s) for giveaway **#{giveaway_id}**: " + ", ".join(f"<@{uid}>" for uid in winners),
                       allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))

    @commands.group(name="ticket", invoke_without_command=True)
    async def ticket_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: `{ctx.clean_prefix}ticket setup <category> <staff_role> [transcript_channel]` | `ticket panel` | `ticket panel-disable <panel_id>` | `ticket panels [limit] [page] [status]` | `ticket list [limit] [page] [member]` | `ticket history [limit] [page] [member]` | `ticket config` | `ticket stats` | `ticket finalize <ticket_id>` | `ticket open [reason]` | `ticket close`")

    @ticket_prefix.command(name="setup")
    async def ticket_setup_prefix(self, ctx: commands.Context, category: discord.CategoryChannel,
                                  staff_role: discord.Role, transcript_channel: discord.TextChannel | None = None) -> None:
        database, guild, actor = self._database(ctx)
        if staff_role.is_default() or staff_role.managed:
            await ctx.reply("Choose a normal, unmanaged staff role.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            await CommunityWorkflowService(session).configure_tickets(
                guild.id, actor.id, category.id, staff_role.id,
                transcript_channel.id if transcript_channel else None)
        audit_event = getattr(self.bot, "_audit_event", None)
        if callable(audit_event):
            await audit_event(
                guild, "ticket_settings_configured", actor_id=actor.id,
                channel_id=ctx.channel.id if ctx.channel is not None else None,
                resource_type="guild_ticket_settings", resource_id=guild.id,
                details={
                    "category_id": category.id,
                    "staff_role_id": staff_role.id,
                    "transcript_channel_id": transcript_channel.id if transcript_channel else None,
                },
            )
        await ctx.reply("Ticket settings saved.", mention_author=False)

    @ticket_prefix.command(name="panel", help="Publish a persistent button for members to open private tickets (requires community.manage).")
    async def ticket_panel_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        if not isinstance(ctx.channel, discord.TextChannel):
            await ctx.reply("Publish ticket panels in a server text channel.", mention_author=False)
            return
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
        try:
            message, panel_id, error = await publish_ticket_panel(database, guild, actor, ctx.channel)
        except ValueError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if panel_id is None:
            await ctx.reply(error or "The panel could not be activated. The posted message was left inert.", mention_author=False)
            return
        audit_event = getattr(self.bot, "_audit_event", None)
        if callable(audit_event):
            try:
                await audit_event(
                    guild, "ticket_panel_published", actor_id=actor.id,
                    channel_id=ctx.channel.id, resource_type="community_ticket_panel",
                    resource_id=panel_id, details={"panel_id": panel_id, "message_id": message.id},
                )
            except Exception:
                log.exception("Could not audit ticket panel publication in guild %s.", guild.id)
        await ctx.reply(f"Ticket panel **#{panel_id}** published.", mention_author=False)

    @ticket_prefix.command(name="panel-disable", help="Deactivate a ticket panel without deleting its message (requires community.manage).")
    async def ticket_panel_disable_prefix(self, ctx: commands.Context, panel_id: int) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
        try:
            result = await deactivate_ticket_panel(database, guild, panel_id)
        except ValueError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        panel_id, was_active, message_updated = result
        if panel_id is None:
            await ctx.reply("Ticket panel not found in this server.", mention_author=False)
            return
        if was_active:
            audit_event = getattr(self.bot, "_audit_event", None)
            if callable(audit_event):
                try:
                    await audit_event(
                        guild, "ticket_panel_deactivated", actor_id=actor.id,
                        resource_type="community_ticket_panel", resource_id=panel_id,
                        details={"panel_id": panel_id, "message_updated": message_updated},
                    )
                except Exception:
                    log.exception("Could not audit ticket panel deactivation %s.", panel_id)
        if message_updated:
            await ctx.reply(f"Ticket panel **#{panel_id}** is now disabled. Its message was retained.", mention_author=False)
        else:
            await ctx.reply(
                f"Ticket panel **#{panel_id}** is disabled in the database; its Discord message could not be updated. The button cannot open tickets, and the message was retained.",
                mention_author=False,
            )

    @ticket_prefix.command(name="panels", help="List published ticket panels in this server (requires community.manage); status is all, active or inactive; use page to browse beyond the first 25.")
    async def ticket_panels_prefix(
        self, ctx: commands.Context, limit: int = 10, page: int = 1, status: str = "all",
    ) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            try:
                panels, has_more = await CommunityWorkflowService(session).list_ticket_panels_page(
                    guild.id, limit, page, status,
                )
            except ValueError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        await ctx.reply(
            format_ticket_panel_inventory(panels, page=page, limit=limit, has_more=has_more, status=status),
            mention_author=False,
        )

    @ticket_prefix.command(name="list", help="List open tickets for staff (requires community.manage); optionally filter by opener; use page to browse beyond the first 25.")
    async def ticket_list_prefix(
        self, ctx: commands.Context, limit: int = 10, page: int = 1,
        member: discord.Member | None = None,
    ) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            try:
                tickets, has_more = await CommunityWorkflowService(session).list_open_tickets_page(
                    guild.id, limit, page, member.id if member is not None else None,
                )
            except ValueError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        embed = discord.Embed(title="Open tickets", color=discord.Color.blurple())
        member_label = (
            f" for **{discord.utils.escape_markdown(member.display_name)}** (`{member.id}`)"
            if member is not None else ""
        )
        if not tickets:
            embed.description = (
                f"There are no open tickets{member_label} in this server."
                if page == 1 else f"No open tickets{member_label} were found on page {page}."
            )
        else:
            embed.description = (
                f"Showing {len(tickets)} open ticket(s){member_label}."
                if page == 1 else f"Showing {len(tickets)} open ticket(s){member_label} · Page {page}."
            )
        prefix_member_arg = f" {member.mention}" if member is not None else ""
        slash_member_arg = f" member:{member.mention}" if member is not None else ""
        navigation = []
        if page > 1:
            navigation.append(
                f"Previous: `;ticket list {limit} {page - 1}{prefix_member_arg}` / "
                f"`/ticket list limit:{limit} page:{page - 1}{slash_member_arg}`"
            )
        if has_more and tickets and page < 1000:
            navigation.append(
                f"Next: `;ticket list {limit} {page + 1}{prefix_member_arg}` / "
                f"`/ticket list limit:{limit} page:{page + 1}{slash_member_arg}`"
            )
        elif has_more and tickets:
            navigation.append("More tickets exist, but the maximum page (1,000) has been reached.")
        if navigation:
            embed.description = (embed.description or "") + "\n" + " · ".join(navigation)
        for item in tickets:
            opened = item.created_at
            if opened.tzinfo is None:
                opened = opened.replace(tzinfo=UTC)
            embed.add_field(
                name=f"Ticket #{item.id}",
                value=f"<#{item.channel_id}> · <@{item.opener_id}> · {discord.utils.format_dt(opened, style='R')}",
                inline=False,
            )
        await ctx.reply(embed=embed, mention_author=False)

    @ticket_prefix.command(name="history", help="List closed tickets for staff without exposing transcripts (requires community.manage); optionally filter by opener; use page to browse beyond the first 25.")
    async def ticket_history_prefix(
        self, ctx: commands.Context, limit: int = 10, page: int = 1,
        member: discord.Member | None = None,
    ) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            try:
                tickets, has_more = await CommunityWorkflowService(session).list_closed_tickets_page(
                    guild.id, limit, page, member.id if member is not None else None,
                )
            except ValueError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        await ctx.reply(
            embed=format_closed_ticket_inventory(tickets, page=page, limit=limit, has_more=has_more, member=member),
            mention_author=False,
        )

    @ticket_prefix.command(name="config", help="Show the current ticket category, staff role and transcript destination (requires community.manage).")
    async def ticket_config_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            settings = await CommunityWorkflowService(session).ticket_settings(guild.id)
        await ctx.reply(embed=format_ticket_configuration(settings), mention_author=False)

    @ticket_prefix.command(name="stats", help="Show aggregate ticket and ticket-panel counts for this server (requires community.manage).")
    async def ticket_stats_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            summary = await CommunityWorkflowService(session).ticket_operations_summary(guild.id)
        await ctx.reply(
            embed=format_ticket_operations_summary(summary),
            mention_author=False,
        )

    @ticket_prefix.command(name="open")
    async def ticket_open_prefix(self, ctx: commands.Context, *, reason: str = "No details provided") -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            service = CommunityWorkflowService(session)
            settings = await service.ticket_settings(guild.id)
            if settings is None or settings.category_id is None or settings.staff_role_id is None:
                await ctx.reply("Tickets are not configured. Ask a server administrator to run ticket setup.", mention_author=False)
                return
            existing = await session.scalar(select(CommunityTicket).where(
                CommunityTicket.guild_id == guild.id, CommunityTicket.opener_id == actor.id,
                CommunityTicket.status == "open"))
            if existing is not None:
                await ctx.reply(f"You already have an open ticket: <#{existing.channel_id}>.", mention_author=False)
                return
            category = guild.get_channel(settings.category_id)
            staff_role = guild.get_role(settings.staff_role_id)
        if not isinstance(category, discord.CategoryChannel) or staff_role is None:
            await ctx.reply("Ticket configuration is invalid. Please contact an administrator.", mention_author=False)
            return
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            actor: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True),
            staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)
        channel = None
        try:
            channel = await guild.create_text_channel(
                name=f"ticket-{actor.name[:30]}".lower().replace(" ", "-"),
                category=category, overwrites=overwrites,
                topic=f"Calypsa ticket for user {actor.id}; reason: {reason[:300]}",
                reason=f"Ticket opened by {actor.id}")
            await channel.send(
                f"{actor.mention} {staff_role.mention} — your ticket is open. A staff member will be with you shortly.\n"
                f"**Reason:** {discord.utils.escape_mentions(reason[:500])}",
                allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False),
            )
            async with database.session() as session:
                item = await CommunityWorkflowService(session).create_ticket(
                    guild.id, channel.id, actor.id,
                )
        except IntegrityError:
            cleanup_error = None
            if channel is not None:
                try:
                    await channel.delete(reason="Calypsa ticket creation lost an open-ticket race")
                except discord.HTTPException as exc:
                    cleanup_error = exc
                    log.exception("Could not remove duplicate ticket channel %s.", channel.id)
            if cleanup_error is not None and channel is not None:
                audit_event = getattr(self.bot, "_audit_event", None)
                if callable(audit_event):
                    await audit_event(
                        guild, "ticket_channel_cleanup_failed", actor_id=actor.id,
                        target_id=actor.id, channel_id=channel.id,
                        resource_type="discord_channel", resource_id=channel.id,
                        details={"cleanup_reason": "duplicate_open_race", "error_type": type(cleanup_error).__name__},
                    )
                await ctx.reply(
                    f"An open ticket already exists, but I could not remove the extra channel (ID: {channel.id}). A staff member must delete it manually.",
                    mention_author=False,
                )
            else:
                await ctx.reply("You already have an open ticket. Use that ticket or close it before opening another.", mention_author=False)
            return
        except Exception:
            log.exception("Ticket creation failed in guild %s.", guild.id)
            cleanup_error = None
            if channel is not None:
                try:
                    await channel.delete(reason="Calypsa ticket creation failed before persistence")
                except discord.HTTPException as exc:
                    cleanup_error = exc
                    log.exception("Could not clean up failed ticket channel %s.", channel.id)
            if cleanup_error is not None and channel is not None:
                audit_event = getattr(self.bot, "_audit_event", None)
                if callable(audit_event):
                    await audit_event(
                        guild, "ticket_channel_cleanup_failed", actor_id=actor.id,
                        target_id=actor.id, channel_id=channel.id,
                        resource_type="discord_channel", resource_id=channel.id,
                        details={"cleanup_reason": "ticket_creation_failure", "error_type": type(cleanup_error).__name__},
                    )
                await ctx.reply(
                    f"The ticket could not be created and its temporary channel (ID: {channel.id}) could not be removed. A staff member must delete it manually.",
                    mention_author=False,
                )
            else:
                await ctx.reply("The ticket could not be created. Please try again later.", mention_author=False)
            return
        audit_event = getattr(self.bot, "_audit_event", None)
        if callable(audit_event):
            await audit_event(
                guild, "ticket_opened", actor_id=actor.id, target_id=actor.id,
                channel_id=channel.id, resource_type="community_ticket",
                resource_id=item.id,
                details={"ticket_id": item.id, "reason_length": len(reason)},
            )
        await ctx.reply(f"Your ticket has been created: {channel.mention}.", mention_author=False)

    @ticket_prefix.command(name="close")
    async def ticket_close_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            service = CommunityWorkflowService(session)
            item = await service.ticket(ctx.channel.id)
            settings = await service.ticket_settings(guild.id)
            if item is None:
                await ctx.reply("This channel is not an open Calypsa ticket.", mention_author=False)
                return
        staff_role = guild.get_role(settings.staff_role_id) if settings and settings.staff_role_id else None
        if actor.id != item.opener_id and (staff_role is None or staff_role not in actor.roles) and actor.id != guild.owner_id:
            await ctx.reply("Only the ticket opener or configured staff can close this ticket.", mention_author=False)
            return
        messages = [message async for message in ctx.channel.history(limit=200, oldest_first=False)]
        messages.reverse()
        transcript = build_ticket_transcript(messages)
        try:
            async with database.session() as session:
                service = CommunityWorkflowService(session)
                item = await service.ticket(ctx.channel.id)
                if item is None:
                    await ctx.reply("This ticket has already been closed.", mention_author=False)
                    return
                if settings and settings.transcript_channel_id:
                    destination = guild.get_channel(settings.transcript_channel_id)
                    if not isinstance(destination, discord.TextChannel):
                        await ctx.reply(
                            "The transcript archive channel is unavailable; this ticket remains open.",
                            mention_author=False,
                        )
                        return
                    marker = f"[Calypsa ticket transcript #{item.id}]"
                    already_archived = False
                    async for archived in destination.history(limit=100):
                        if (
                            self.bot.user is not None
                            and archived.author.id == self.bot.user.id
                            and marker in archived.content
                        ):
                            already_archived = True
                            break
                    if not already_archived:
                        transcript_file = discord.File(
                            io.BytesIO((transcript or "No messages recorded.").encode("utf-8")),
                            filename=f"ticket-{item.id}-transcript.txt",
                        )
                        await destination.send(
                            f"{marker}\n**Ticket transcript · #{item.id}**",
                            file=transcript_file,
                        )
                closed = await service.close_ticket(item, actor.id, transcript)
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Ticket transcript archival failed for channel %s.", ctx.channel.id)
            await ctx.reply(
                "The transcript could not be archived, so the ticket remains open. Fix archive permissions and retry.",
                mention_author=False,
            )
            return
        if not closed:
            await ctx.reply("This ticket has already been closed.", mention_author=False)
            return
        audit_event = getattr(self.bot, "_audit_event", None)
        if callable(audit_event):
            await audit_event(
                guild, "ticket_closed", actor_id=actor.id, target_id=item.opener_id,
                channel_id=ctx.channel.id, resource_type="community_ticket",
                resource_id=item.id,
                details={"ticket_id": item.id, "transcript_characters": len(transcript)},
            )
        await ctx.reply("Ticket closed. This channel will be removed in 10 seconds.", mention_author=False)
        try:
            await ctx.channel.delete(delay=10)
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.exception("Closed ticket channel %s could not be deleted.", ctx.channel.id)
            if callable(audit_event):
                await audit_event(
                    guild, "ticket_channel_delete_failed", actor_id=actor.id,
                    target_id=item.opener_id, channel_id=ctx.channel.id,
                    resource_type="community_ticket", resource_id=item.id,
                    details={"error_type": type(exc).__name__},
                )
            await ctx.reply(
                "The ticket is closed and archived, but I could not delete this channel. "
                "A staff member can remove it manually.",
                mention_author=False,
            )


    @ticket_prefix.command(name="finalize", help="Retry deletion of an already-closed ticket channel after explicit confirmation (requires community.manage).")
    async def ticket_finalize_prefix(self, ctx: commands.Context, ticket_id: int) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return
            try:
                item = await CommunityWorkflowService(session).ticket_for_finalization(guild.id, ticket_id)
            except ValueError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        if item is None:
            await ctx.reply("No closed ticket with that ID exists in this server. Open tickets cannot be finalized.", mention_author=False)
            return
        channel = await resolve_closed_ticket_channel(guild, item.channel_id)
        if channel is None:
            await ctx.reply("The closed ticket channel is missing or is not a text channel. No action was taken.", mention_author=False)
            return
        if guild.me is None or not channel.permissions_for(guild.me).manage_channels:
            await ctx.reply("I need Manage Channels in the closed ticket channel before I can offer cleanup.", mention_author=False)
            return
        view = TicketChannelFinalizationView(
            bot=self.bot, database=database, guild=guild, ticket_id=item.id,
            channel_id=item.channel_id, actor_id=actor.id, opener_id=item.opener_id,
        )
        try:
            view.message = await actor.send(
                f"Ticket #{item.id} is already closed in **{discord.utils.escape_markdown(guild.name)}**. "
                f"Confirm deletion of channel {item.channel_id}. The transcript and ticket record will be preserved.",
                view=view,
            )
        except (discord.Forbidden, discord.HTTPException):
            await ctx.reply(
                "I could not send a private confirmation. Use /ticket finalize for an ephemeral confirmation instead.",
                mention_author=False,
            )
            return
        await ctx.reply("A private ticket-finalization confirmation was sent to your DMs.", mention_author=False, delete_after=30)

    @commands.group(name="blacklist", invoke_without_command=True)
    async def blacklist_prefix(self, ctx: commands.Context) -> None:
        await ctx.send("Usage: " + ctx.clean_prefix + "blacklist add <user> <reason> | blacklist remove <user_id> | blacklist list")

    @blacklist_prefix.command(name="add")
    async def blacklist_add_prefix(self, ctx: commands.Context, target: discord.User, *, reason: str) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.blacklist.manage"):
                await ctx.reply("Missing Calypsa permission: moderation.blacklist.manage.", mention_author=False)
                return
            await ModerationBlacklistService(session).add(guild.id, target.id, reason, actor.id)
        member = guild.get_member(target.id)
        if member is not None:
            me = guild.me
            if member.id == guild.owner_id or (actor.id != guild.owner_id and actor.top_role <= member.top_role):
                await ctx.reply("Blacklist entry saved, but the current member cannot be banned due to role hierarchy.", mention_author=False)
                return
            if me is None or not me.guild_permissions.ban_members or me.top_role <= member.top_role:
                await ctx.reply("Blacklist entry saved, but the bot cannot ban this member. It will retry only if they rejoin.", mention_author=False)
                return
            try:
                await guild.ban(member, reason=f"Calypsa blacklist: {reason[:400]}")
            except discord.HTTPException:
                log.exception("Immediate blacklist ban failed for user %s in guild %s.", target.id, guild.id)
                await ctx.reply("Blacklist entry saved, but Discord rejected the immediate ban.", mention_author=False)
                return
        await ctx.reply(f"Added {target} ({target.id}) to the server blacklist.", mention_author=False)

    @blacklist_prefix.command(name="remove")
    async def blacklist_remove_prefix(self, ctx: commands.Context, user_id: int) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.blacklist.manage"):
                await ctx.reply("Missing Calypsa permission: moderation.blacklist.manage.", mention_author=False)
                return
            removed = await ModerationBlacklistService(session).remove(guild.id, user_id, actor.id)
        await ctx.reply("Blacklist entry removed." if removed else "Blacklist entry not found.", mention_author=False)

    @blacklist_prefix.command(name="list")
    async def blacklist_list_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "moderation.blacklist.manage"):
                await ctx.reply("Missing Calypsa permission: moderation.blacklist.manage.", mention_author=False)
                return
            entries = await ModerationBlacklistService(session).list(guild.id, 20)
        if not entries:
            await ctx.reply("The server blacklist is empty.", mention_author=False)
            return
        lines = [f"**{entry.user_id}** — {discord.utils.escape_markdown(entry.reason[:120])}" for entry in entries]
        await ctx.reply("\n".join(lines), mention_author=False)

    # ---- Backup & recovery -------------------------------------------------


    @commands.group(name="schedule", invoke_without_command=True)
    async def schedule_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(
            f"Usage: {ctx.clean_prefix}schedule create <channel> <ISO-8601 time> <message> | "
            f"{ctx.clean_prefix}schedule list | {ctx.clean_prefix}schedule cancel <job_id> | "
            f"{ctx.clean_prefix}schedule inspect <job_id> | {ctx.clean_prefix}schedule retry <job_id> I_CONFIRM_SAFE_RETRY [note] | {ctx.clean_prefix}schedule health | "
            f"{ctx.clean_prefix}schedule resolve <job_id> sent|retry|applied|not_applied <confirmation> [note] | "
            f"{ctx.clean_prefix}schedule requests | {ctx.clean_prefix}schedule approve <job_id> [note] | "
            f"{ctx.clean_prefix}schedule reject <job_id> [note]"
        )

    @schedule_prefix.command(name="create")
    async def schedule_create_prefix(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel,
        run_at: str,
        *,
        message: str,
    ) -> None:
        database, guild, actor = self._database(ctx)
        if channel.guild.id != guild.id:
            await ctx.reply("Choose a text channel from this server.", mention_author=False)
            return
        if not message.strip() or len(message) > 2000:
            await ctx.reply("Message content must contain 1–2,000 characters.", mention_author=False)
            return
        try:
            scheduled_at = parse_schedule_time(run_at)
            async with database.session() as session:
                subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
                permissions = RBACService(session)
                direct = (await permissions.check(subject, "automation.schedule")).allowed
                request = (await permissions.check(subject, "automation.schedule.request")).allowed
                if not direct and not request:
                    await ctx.reply("Missing Calypsa permission: automation.schedule.request.", mention_author=False)
                    return
                requires_approval = not direct
                job = await SchedulerService(session).enqueue(
                    guild_id=guild.id,
                    job_type="send_message",
                    payload={"channel_id": channel.id, "content": message},
                    run_at=scheduled_at,
                    created_by=actor.id,
                    requires_approval=requires_approval,
                )
                await session.commit()
        except SchedulerError as exc:
            await ctx.reply(f"Could not schedule message: {exc}", mention_author=False)
            return
        if job.status == "pending_approval":
            await ctx.reply(
                f"Schedule request #{job.id} was submitted for staff approval. It will not be sent until approved.",
                mention_author=False,
            )
        else:
            await ctx.reply(
                f"Scheduled message #{job.id} for {channel.mention} at "
                f"{discord.utils.format_dt(scheduled_at, style='F')} "
                f"({discord.utils.format_dt(scheduled_at, style='R')}).",
                mention_author=False,
            )

    @schedule_prefix.command(name="list")
    async def schedule_list_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            service = RBACService(session)
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            can_manage = (await service.check(subject, "automation.manage")).allowed
            can_schedule = (await service.check(subject, "automation.schedule")).allowed
            can_request = (await service.check(subject, "automation.schedule.request")).allowed
            if not can_manage and not can_schedule and not can_request:
                await ctx.reply("Missing Calypsa permission: automation.schedule.", mention_author=False)
                return
            jobs = await SchedulerService(session).list_jobs(
                guild_id=guild.id,
                created_by=None if can_manage else actor.id,
                limit=20,
            )
        if not jobs:
            await ctx.reply("No scheduled jobs were found.", mention_author=False)
            return
        lines = [
            f"**#{job.id}** · {job.job_type} · **{job.status}** · "
            f"{discord.utils.format_dt(job.run_at, style='R')} · Channel ID {job.payload.get('channel_id', 'N/A')}"
            + (" · DELIVERY OUTCOME UNKNOWN — inspect the channel before manually retrying." if job.status == "delivery_unknown" else "")
            + (f" · Delivered message ID {job.delivered_message_id}" if job.delivered_message_id else "")
            for job in jobs
        ]
        await ctx.reply("**Scheduled jobs**\n" + "\n".join(lines), mention_author=False)

    @schedule_prefix.command(name="cancel")
    async def schedule_cancel_prefix(self, ctx: commands.Context, job_id: int) -> None:
        database, guild, actor = self._database(ctx)
        if job_id <= 0:
            await ctx.reply("Job ID must be a positive integer.", mention_author=False)
            return
        async with database.session() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            permissions = RBACService(session)
            can_manage = (await permissions.check(subject, "automation.manage")).allowed
            can_schedule = (await permissions.check(subject, "automation.schedule")).allowed
            can_request = (await permissions.check(subject, "automation.schedule.request")).allowed
            if not can_manage and not can_schedule and not can_request:
                await ctx.reply("Missing Calypsa permission: automation.schedule.request.", mention_author=False)
                return
            cancelled = await SchedulerService(session).cancel(
                guild_id=guild.id,
                job_id=job_id,
                actor_id=actor.id,
                allow_manage=can_manage,
            )
            await session.commit()
        if cancelled:
            await ctx.reply(f"Scheduled job #{job_id} was cancelled.", mention_author=False)
        else:
            await ctx.reply(
                "The job was not found, is no longer pending, or you do not own it.",
                mention_author=False,
            )

    @schedule_prefix.command(name="health")
    async def schedule_health_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automation.manage"):
                await ctx.reply("Missing Calypsa permission: automation.manage.", mention_author=False)
                return
            summary = await SchedulerService(session).get_health_summary(guild_id=guild.id)
        counts = summary["status_counts"]
        lines = [
            f"Total jobs: {summary['total']}",
            f"Queued: {counts.get('queued', 0)}",
            f"Due and waiting: {summary['due_queued']}",
            f"Running: {counts.get('running', 0)}",
            f"Expired worker leases: {summary['expired_running']}",
            f"Oldest overdue job age: {summary['oldest_due_age_seconds'] if summary['oldest_due_age_seconds'] is not None else 'N/A'} seconds",
            f"Pending approval: {counts.get('pending_approval', 0)}",
            f"Oldest pending approval age: {summary['oldest_pending_approval_age_seconds'] if summary['oldest_pending_approval_age_seconds'] is not None else 'N/A'} seconds",
            f"Delivery outcome unknown: {summary['delivery_unknown']}",
            f"Failed: {counts.get('failed', 0)}",
        ]
        if (summary["due_queued"] or summary["expired_running"] or summary["delivery_unknown"]
                or (summary["oldest_due_age_seconds"] or 0) >= 300
                or (summary["oldest_pending_approval_age_seconds"] or 0) >= 86400):
            lines.append("Attention required: review overdue jobs, stale approvals, worker leases, or unknown deliveries.")
        else:
            lines.append("No immediate scheduler warning was detected.")
        await ctx.reply("**Automation health**\n" + "\n".join(lines), mention_author=False)

    @schedule_prefix.command(name="inspect")
    async def schedule_inspect_prefix(self, ctx: commands.Context, job_id: int) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automation.manage"):
                await ctx.reply("Missing Calypsa permission: automation.manage.", mention_author=False)
                return
            job = await SchedulerService(session).get_job(guild_id=guild.id, job_id=job_id)
        if job is None:
            await ctx.reply("That scheduled job was not found in this server.", mention_author=False)
            return
        channel_id = job.payload.get("channel_id", "N/A")
        lines = [
            f"**Scheduled job #{job.id}**",
            f"Status: {job.status}",
            f"Type: {job.job_type}",
            f"Destination channel ID: {channel_id}",
            f"Created by: {job.created_by or 'Unknown'}",
            f"Delivery started: {job.delivery_started_at or 'N/A'}",
            f"Delivered message ID: {job.delivered_message_id or 'Unknown'}",
            f"Last resolved by: {job.delivery_resolved_by or 'N/A'}",
            f"Resolution: {job.delivery_resolution or 'N/A'}",
            f"Resolved at: {job.delivery_resolved_at or 'N/A'}",
            f"Last diagnostic: {job.last_error or 'None'}",
        ]
        if job.status == "delivery_unknown":
            lines.append("Inspect the destination channel before resolving this job.")
        await ctx.reply("\n".join(lines), mention_author=False)

    @schedule_prefix.command(name="retry")
    async def schedule_retry_prefix(
        self, ctx: commands.Context, job_id: int, confirmation: str, *, note: str = "",
    ) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                if not await self._allowed(session, guild, actor, "automation.manage"):
                    await ctx.reply("Missing Calypsa permission: automation.manage.", mention_author=False)
                    return
                changed = await SchedulerService(session).retry_failed(
                    guild_id=guild.id, job_id=job_id, actor_id=actor.id,
                    confirmation=confirmation, note=note,
                )
                await session.commit()
        except SchedulerError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if changed:
            await ctx.reply(f"Failed scheduled job #{job_id} was manually re-queued.", mention_author=False)
        else:
            await ctx.reply("The job is not a retryable failed job in this server.", mention_author=False)

    @schedule_prefix.command(name="resolve")
    async def schedule_resolve_prefix(
        self, ctx: commands.Context, job_id: int, action: str,
        confirmation: str, *, note: str = "",
    ) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                if not await self._allowed(session, guild, actor, "automation.manage"):
                    await ctx.reply("Missing Calypsa permission: automation.manage.", mention_author=False)
                    return
                changed = await SchedulerService(session).resolve_delivery_unknown(
                    guild_id=guild.id, job_id=job_id, actor_id=actor.id,
                    action=action.lower(), confirmation=confirmation, note=note,
                )
                await session.commit()
        except SchedulerError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if changed:
            result = {
                "sent": "marked as delivered",
                "retry": "queued after duplicate risk was accepted",
                "applied": "marked as applied",
                "not_applied": "queued after verifying the action was not applied",
            }[action.lower()]
            await ctx.reply(f"Scheduled job #{job_id} was {result}.", mention_author=False)
        else:
            await ctx.reply("The job is not an unresolved delivery in this server, or it was already resolved.", mention_author=False)

    @schedule_prefix.command(name="requests")
    async def schedule_requests_prefix(self, ctx: commands.Context) -> None:
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "automation.schedule.approve"):
                await ctx.reply("Missing Calypsa permission: automation.schedule.approve.", mention_author=False)
                return
            jobs = await SchedulerService(session).list_pending_approvals(guild_id=guild.id)
        if not jobs:
            await ctx.reply("There are no schedule requests awaiting approval.", mention_author=False)
            return
        lines = [f"**#{job.id}** · requested by <@{job.created_by}> · {discord.utils.format_dt(job.run_at, style='R')} · Channel ID {job.payload.get('channel_id', 'N/A')}" for job in jobs]
        await ctx.reply("**Pending schedule requests**\n" + "\n".join(lines), mention_author=False)

    @schedule_prefix.command(name="approve")
    async def schedule_approve_prefix(self, ctx: commands.Context, job_id: int, *, note: str = "") -> None:
        await self._review_schedule_prefix(ctx, job_id, approve=True, note=note)

    @schedule_prefix.command(name="reject")
    async def schedule_reject_prefix(self, ctx: commands.Context, job_id: int, *, note: str = "") -> None:
        await self._review_schedule_prefix(ctx, job_id, approve=False, note=note)

    async def _review_schedule_prefix(self, ctx: commands.Context, job_id: int, *, approve: bool, note: str) -> None:
        database, guild, actor = self._database(ctx)
        if job_id <= 0:
            await ctx.reply("Job ID must be a positive integer.", mention_author=False)
            return
        try:
            async with database.session() as session:
                if not await self._allowed(session, guild, actor, "automation.schedule.approve"):
                    await ctx.reply("Missing Calypsa permission: automation.schedule.approve.", mention_author=False)
                    return
                changed = await SchedulerService(session).review_request(
                    guild_id=guild.id, job_id=job_id, actor_id=actor.id,
                    approve=approve, note=note,
                )
                await session.commit()
        except SchedulerError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        if changed:
            action = "approved and queued" if approve else "rejected"
            await ctx.reply(f"Schedule request #{job_id} was {action}.", mention_author=False)
        else:
            await ctx.reply("The request was not found, is no longer pending, or cannot be approved by its requester.", mention_author=False)

    @commands.group(name="backup", invoke_without_command=True)
    async def backup_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}backup create | list | verify <backup_id> | preview <backup_id> | restore-request <backup_id> | restore-confirm <request_id> <token>")

    @backup_prefix.command(name="create")
    async def backup_create_prefix(self, ctx: commands.Context) -> None:
        from calypsa.backups import BackupService
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "backup.manage"):
                await ctx.reply("Missing Calypsa permission: backup.manage.", mention_author=False)
                return
            item = await BackupService(session).create(guild.id, actor.id)
            await session.commit()
        await ctx.reply(f"Configuration backup created: `{item.backup_id}` · schema v{item.schema_version} · checksum `{item.checksum[:12]}…`.", mention_author=False)

    @backup_prefix.command(name="list")
    async def backup_list_prefix(self, ctx: commands.Context) -> None:
        from calypsa.backups import BackupService
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "backup.manage"):
                await ctx.reply("Missing Calypsa permission: backup.manage.", mention_author=False)
                return
            items = await BackupService(session).list(guild.id, 10)
        if not items:
            await ctx.reply("No configuration backups exist for this server.", mention_author=False)
            return
        lines = [f"`{item.backup_id}` · {discord.utils.format_dt(item.created_at, style='R')} · schema v{item.schema_version}" for item in items]
        await ctx.reply("**Recent configuration backups**\n" + "\n".join(lines), mention_author=False)

    @backup_prefix.command(name="verify")
    async def backup_verify_prefix(self, ctx: commands.Context, backup_id: str) -> None:
        from calypsa.backups import BackupError, BackupService
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "backup.manage"):
                await ctx.reply("Missing Calypsa permission: backup.manage.", mention_author=False)
                return
            try:
                item, valid, message = await BackupService(session).verify(guild.id, backup_id)
            except BackupError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        await ctx.reply(f"Backup `{item.backup_id}`: **{'VALID' if valid else 'INVALID'}** — {message}", mention_author=False)

    @backup_prefix.command(name="preview")
    async def backup_preview_prefix(self, ctx: commands.Context, backup_id: str) -> None:
        from calypsa.backups import BackupError, BackupService
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "backup.manage"):
                await ctx.reply("Missing Calypsa permission: backup.manage.", mention_author=False)
                return
            try:
                item, summary = await BackupService(session).preview(guild.id, backup_id)
            except BackupError as exc:
                await ctx.reply(str(exc), mention_author=False)
                return
        lines = [
            f"`{table}`: {counts['would_add']} new · {counts['unchanged']} unchanged · {counts['conflict']} conflicts"
            for table, counts in summary.items()
            if any(counts.values())
        ]
        body = "\n".join(lines) or "No configuration rows are present in this snapshot."
        if len(body) > 1700:
            body = body[:1650] + "\n…Additional tables omitted from this preview."
        await ctx.reply(
            f"**Read-only restore preview** for `{item.backup_id}`\n"
            "No data was changed. Existing records with different values are conflicts and will not be overwritten.\n"
            + body,
            mention_author=False,
        )
    @backup_prefix.command(name="restore-request")
    async def backup_restore_request_prefix(self, ctx: commands.Context, backup_id: str) -> None:
        from calypsa.backups import BackupError, BackupService
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "backup.manage"):
                await ctx.reply("Missing Calypsa permission: backup.manage.", mention_author=False)
                return
        try:
            async with database.sessions.begin() as session:
                subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
                if not (await RBACService(session).check(subject, "backup.manage")).allowed:
                    raise BackupError("Missing Calypsa permission: backup.manage.")
                request, token = await BackupService(session).create_restore_request(guild.id, actor.id, backup_id)
            await actor.send(
                "**Calypsa backup restore authorization**\n"
                f"Server: **{discord.utils.escape_markdown(guild.name)}** ({guild.id})\n"
                f"Request ID: {request.request_id}\n"
                f"One-time token: {token}\n"
                "Expires in 5 minutes. Keep this message private. In the server, run restore-confirm with the request ID and token. "
                "The restore only adds missing configuration and never overwrites or deletes records."
            )
            await ctx.reply("A one-time restore token was sent to you by DM. It was not posted in this server.", mention_author=False)
        except discord.Forbidden:
            await ctx.reply("I could not send you a private message. Enable DMs from server members and run restore-request again. The unused authorization will expire automatically.", mention_author=False)
        except BackupError as exc:
            await ctx.reply(f"Restore request rejected: {exc}", mention_author=False)

    @backup_prefix.command(name="restore-confirm")
    async def backup_restore_confirm_prefix(self, ctx: commands.Context, request_id: str, token: str) -> None:
        # Delete the invocation before processing its credential; refuse if deletion fails.
        try:
            await ctx.message.delete()
        except (discord.Forbidden, discord.HTTPException):
            await ctx.reply("Confirmation was not processed because I could not delete the message containing your token. Grant Manage Messages and try again.", mention_author=False)
            return
        from calypsa.backups import BackupError, BackupService
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "backup.manage"):
                await actor.send("Restore confirmation denied: missing Calypsa permission backup.manage.")
                return
        try:
            async with database.sessions.begin() as session:
                subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
                if not (await RBACService(session).check(subject, "backup.manage")).allowed:
                    raise BackupError("Missing Calypsa permission: backup.manage.")
                result = await BackupService(session).restore_additive(guild.id, actor.id, request_id, token)
            await actor.send(
                f"**Additive restore completed** for **{discord.utils.escape_markdown(guild.name)}**. "
                f"Added: {result['added']} · Unchanged: {result['unchanged']} · Conflicts: {result['conflicts']}. "
                "No existing records were overwritten or deleted."
            )
        except BackupError as exc:
            await actor.send(f"Restore stopped: {exc}")
        except Exception:
            log.exception("Unexpected prefix additive backup restore failure in guild %s", guild.id)
            await actor.send("Restore failed unexpectedly. The database transaction was rolled back; no partial restore was committed.")

    async def _social_manage_allowed(self, ctx: commands.Context):
        database, guild, actor = self._database(ctx)
        async with database.session() as session:
            if not await self._allowed(session, guild, actor, "community.manage"):
                await ctx.reply("Missing Calypsa permission: community.manage.", mention_author=False)
                return None
        return database, guild, actor

    @commands.group(name="counter", invoke_without_command=True)

    async def counter_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}counter add <channel_id> <metric> <label> | remove <id> | list")

    @counter_prefix.command(name="list")

    async def counter_list_prefix(self, ctx: commands.Context) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, _ = allowed
        async with database.session() as session: rows = await CommunityService(session).list_counters(guild.id)
        await ctx.reply("\n".join(f"#{row.id} <#{row.channel_id}> {row.metric} → {row.label_format}" for row in rows) or "No counters configured.", mention_author=False)

    @counter_prefix.command(name="add")

    async def counter_add_prefix(self, ctx: commands.Context, channel_id: str, metric: str, *, label: str) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        try: channel_id_int = int(channel_id)
        except ValueError: await ctx.reply("Channel ID must be numeric.", mention_author=False); return
        database, guild, actor = allowed
        try:
            async with database.session() as session: row = await CommunityService(session).upsert_counter(guild.id, actor.id, channel_id_int, metric, label)
        except ValueError as exc: await ctx.reply(str(exc), mention_author=False); return
        await ctx.reply(f"Counter #{row.id} configured.", mention_author=False)

    @counter_prefix.command(name="remove")

    async def counter_remove_prefix(self, ctx: commands.Context, counter_id: str) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        try:
            counter_id_int = int(counter_id)
        except ValueError:
            await ctx.reply("Counter ID must be numeric.", mention_author=False)
            return
        if counter_id_int <= 0:
            await ctx.reply("Counter ID must be a positive integer.", mention_author=False)
            return
        database, guild, _ = allowed
        async with database.session() as session:
            removed = await CommunityService(session).remove_counter(guild.id, counter_id_int)
        await ctx.reply("Counter removed." if removed else "Counter not found.", mention_author=False)

    @commands.group(name="cc", invoke_without_command=True)

    async def custom_command_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}cc add <trigger> <response> [cooldown] | remove <trigger> | list")

    @custom_command_prefix.command(name="list")

    async def custom_command_list_prefix(self, ctx: commands.Context) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, _ = allowed
        async with database.session() as session: rows = await CommunityService(session).list_custom_commands(guild.id)
        await ctx.reply("\n".join(f"**{ctx.clean_prefix}{row.trigger}** · {row.cooldown_seconds}s · {row.response[:120]}" for row in rows) or "No custom commands configured.", mention_author=False)

    @custom_command_prefix.command(name="add")

    async def custom_command_add_prefix(self, ctx: commands.Context, trigger: str, *, response: str) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        payload = response.strip()
        cooldown_seconds = 0
        match = re.search(r"\s--cooldown(?:=|\s+)(\d+)\s*$", payload, flags=re.IGNORECASE)
        if match:
            cooldown_seconds = int(match.group(1))
            payload = payload[:match.start()].rstrip()
        database, guild, actor = allowed
        try:
            async with database.session() as session:
                row = await CommunityService(session).upsert_custom_command(
                    guild.id, actor.id, trigger, payload, cooldown_seconds,
                )
        except ValueError as exc:
            await ctx.reply(str(exc), mention_author=False)
            return
        await ctx.reply(f"Custom command {ctx.clean_prefix}{row.trigger} saved with {row.cooldown_seconds}s cooldown.", mention_author=False)

    @custom_command_prefix.command(name="remove")

    async def custom_command_remove_prefix(self, ctx: commands.Context, trigger: str) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, _ = allowed
        async with database.session() as session: removed = await CommunityService(session).remove_custom_command(guild.id, trigger)
        await ctx.reply("Custom command removed." if removed else "Custom command not found.", mention_author=False)

    @commands.group(name="starboard", invoke_without_command=True)

    async def starboard_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}starboard status | set <channel> [threshold] [emoji] | disable")

    @starboard_prefix.command(name="status")

    async def starboard_status_prefix(self, ctx: commands.Context) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, _ = allowed
        async with database.session() as session: row = await CommunityService(session).get_starboard_settings(guild.id)
        if row is None: await ctx.reply("Starboard is not configured.", mention_author=False); return
        await ctx.reply(f"Enabled: **{row.enabled}** · channel <#{row.channel_id}> · threshold {row.threshold} · emoji {row.emoji}", mention_author=False)

    @starboard_prefix.command(name="set")

    async def starboard_set_prefix(self, ctx: commands.Context, channel: discord.TextChannel, threshold: int = 3, emoji: str = "⭐") -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, actor = allowed
        try:
            async with database.session() as session: row = await CommunityService(session).configure_starboard(guild.id, actor.id, enabled=True, channel_id=channel.id, emoji=emoji, threshold=threshold)
        except ValueError as exc: await ctx.reply(str(exc), mention_author=False); return
        await ctx.reply(f"Starboard enabled in {channel.mention} at {row.threshold} {row.emoji}.", mention_author=False)

    @starboard_prefix.command(name="disable")

    async def starboard_disable_prefix(self, ctx: commands.Context) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, actor = allowed
        async with database.session() as session:
            current = await CommunityService(session).get_starboard_settings(guild.id)
            if current is not None: await CommunityService(session).configure_starboard(guild.id, actor.id, enabled=False, channel_id=current.channel_id, emoji=current.emoji, threshold=current.threshold)
        await ctx.reply("Starboard disabled.", mention_author=False)

    @commands.group(name="sticky", invoke_without_command=True)

    async def sticky_prefix(self, ctx: commands.Context) -> None:
        await ctx.send(f"Usage: {ctx.clean_prefix}sticky set <channel> <message> | list | remove <channel>")

    @sticky_prefix.command(name="list")

    async def sticky_list_prefix(self, ctx: commands.Context) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, _ = allowed
        async with database.session() as session: rows = await CommunityService(session).list_sticky(guild.id)
        await ctx.reply("\n".join(f"<#{row.channel_id}> → {row.content[:120]}" for row in rows) or "No sticky messages configured.", mention_author=False)

    @sticky_prefix.command(name="set")

    async def sticky_set_prefix(self, ctx: commands.Context, channel: discord.TextChannel, *, content: str) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, actor = allowed
        try:
            async with database.session() as session: await CommunityService(session).configure_sticky(guild.id, actor.id, channel.id, content)
        except ValueError as exc: await ctx.reply(str(exc), mention_author=False); return
        await ctx.reply(f"Sticky message configured for {channel.mention}.", mention_author=False)

    @sticky_prefix.command(name="remove")

    async def sticky_remove_prefix(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        allowed = await self._social_manage_allowed(ctx)
        if allowed is None: return
        database, guild, _ = allowed
        async with database.session() as session: removed = await CommunityService(session).remove_sticky(guild.id, channel.id)
        await ctx.reply("Sticky message removed." if removed else "Sticky message not found.", mention_author=False)

    @commands.command(name="serverinfo")
    async def server_info_prefix(self, ctx: commands.Context) -> None:
        """Show read-only server information."""
        if ctx.guild is None:
            await ctx.reply("This command can only be used in a server.", mention_author=False)
            return
        await ctx.reply(embed=server_info_embed(ctx.guild), mention_author=False)

    @commands.command(name="userinfo")
    async def user_info_prefix(self, ctx: commands.Context, member: discord.Member | None = None) -> None:
        """Show public account and server-membership information for a member."""
        if ctx.guild is None:
            await ctx.reply("This command can only be used in a server.", mention_author=False)
            return
        target = member or ctx.author
        if not isinstance(target, discord.Member) or target.guild.id != ctx.guild.id:
            await ctx.reply("Choose a member from this server.", mention_author=False)
            return
        await ctx.reply(embed=user_info_embed(target), mention_author=False)

    @commands.command(name="roleinfo")
    async def role_info_prefix(self, ctx: commands.Context, role: discord.Role) -> None:
        """Show public details and permissions for a server role."""
        if ctx.guild is None:
            await ctx.reply("This command can only be used in a server.", mention_author=False)
            return
        if role.guild.id != ctx.guild.id:
            await ctx.reply("Choose a role from this server.", mention_author=False)
            return
        await ctx.reply(embed=role_info_embed(role), mention_author=False)

    @commands.command(name="channelinfo")
    async def channel_info_prefix(self, ctx: commands.Context, channel: discord.abc.GuildChannel) -> None:
        """Show public details for a server channel."""
        if ctx.guild is None:
            await ctx.reply("This command can only be used in a server.", mention_author=False)
            return
        if channel.guild.id != ctx.guild.id:
            await ctx.reply("Choose a channel from this server.", mention_author=False)
            return
        await ctx.reply(embed=channel_info_embed(channel), mention_author=False)

    @commands.command(name="membercount")
    async def member_count_prefix(self, ctx: commands.Context) -> None:
        """Show the current server member total."""
        if ctx.guild is None:
            await ctx.reply("This command can only be used in a server.", mention_author=False)
            return
        await ctx.reply(embed=member_count_embed(ctx.guild), mention_author=False)
