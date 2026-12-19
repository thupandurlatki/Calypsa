"""Prefix command interface for common Calypsa operations."""
from __future__ import annotations

import logging
from datetime import timedelta

import discord
from discord.ext import commands

from calypsa.automod import AutoModService
from calypsa.channel_management import ChannelManagementError, ChannelManagementService
from calypsa.moderation import ModerationError, ModerationService
from calypsa.rbac import RBACService, Subject
from calypsa.security import QuarantineError, QuarantineService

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

    @commands.command(name="ping")
    async def ping_prefix(self, ctx: commands.Context) -> None:
        await ctx.reply(f"Pong! Gateway latency: **{round(self.bot.latency * 1000)} ms**", mention_author=False)

    @commands.command(name="warn")
    async def warn_prefix(self, ctx: commands.Context, target: discord.Member, *, reason: str) -> None:
        database, guild, actor = self._database(ctx)
        try:
            async with database.session() as session:
                case = await ModerationService(session).execute(guild, actor, target, "warn", reason)
            await ctx.reply(f"Warned {target.mention}. Case **#{case.case_number}**.", mention_author=False)
        except ModerationError as exc:
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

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
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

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
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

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
                if not await self._allowed(session, guild, actor, "automod.manage"):
                    await ctx.reply("Missing Calypsa permission: automod.manage.", mention_author=False)
                    return
                await QuarantineService(session).disable(guild.id, actor.id)
            await ctx.reply("Account-age screening disabled. Existing quarantined members remain quarantined.", mention_author=False)
        except QuarantineError as exc:
            await ctx.reply(f"Action denied: {exc}", mention_author=False)

    @commands.Cog.listener()
    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, (commands.CommandNotFound, commands.DisabledCommand)):
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.reply(f"Missing argument: {error.param.name}. Check command usage.", mention_author=False)
        elif isinstance(error, commands.BadArgument):
            await ctx.reply("Invalid member, role, or number. Check command usage.", mention_author=False)
        elif isinstance(error, commands.NoPrivateMessage):
            await ctx.reply("This command can only be used in a server.", mention_author=False)
        elif isinstance(error, commands.CommandError) and str(error) == "Database is unavailable.":
            await ctx.reply(str(error), mention_author=False)
        else:
            log.exception("Prefix command error", exc_info=error)
            await ctx.reply("An unexpected error occurred. Check the bot logs.", mention_author=False)
