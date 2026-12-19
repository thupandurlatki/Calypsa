"""Discord client and application lifecycle."""
from __future__ import annotations
import logging
from datetime import UTC, datetime, timedelta
import discord
from discord import app_commands
from discord.ext import commands
from calypsa.config import Settings
from calypsa.database import Database
from calypsa.moderation import ModerationError, ModerationService
from calypsa.rbac import RBACService, Subject

log = logging.getLogger(__name__)

class CalypsaBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.message_content = True
        super().__init__(
            command_prefix=commands.when_mentioned_or(settings.command_prefix),
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False),
        )
        self.settings = settings
        self.database: Database | None = None

    async def setup_hook(self) -> None:
        """Initialize infrastructure before synchronizing application commands."""
        if self.settings.database_url:
            self.database = Database(
                self.settings.database_url,
                pool_size=self.settings.db_pool_size,
                max_overflow=self.settings.db_max_overflow,
                pool_timeout=self.settings.db_pool_timeout,
            )
            await self.database.check_connection()
            log.info("Database connection established.")
        else:
            log.warning("DATABASE_URL is not configured; persistence is disabled.")
        register_core_commands(self)
        if self.settings.dev_guild_id:
            guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Synchronized %d development commands.", len(synced))
        else:
            synced = await self.tree.sync()
            log.info("Synchronized %d global commands.", len(synced))

    async def on_ready(self) -> None:
        if self.user is None:
            log.warning("Discord connection established without a resolved bot user.")
            return
        log.info("Logged in as %s (ID: %s).", self.user, self.user.id)
        log.info("Connected to %d guild(s).", len(self.guilds))
        if self.database is not None:
            for guild in self.guilds:
                try:
                    async with self.database.session() as session:
                        await RBACService(session).ensure_builtin_roles(guild.id)
                        await session.commit()
                except Exception:
                    log.exception("Could not initialize built-in Calypsa roles for guild %s.", guild.id)

    async def on_command_error(self, ctx: commands.Context[commands.Bot], error: commands.CommandError) -> None:
        log.error("Prefix command failed: %s", error, exc_info=error)
        await ctx.send("An unexpected error occurred while executing that command.")

    async def close(self) -> None:
        log.info("Closing Calypsa services.")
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
    ) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.guild = guild
        self.actor = actor
        self.targets = targets
        self.reason = reason

    @discord.ui.button(label="Confirm massban", style=discord.ButtonStyle.danger)
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.actor.id:
            await interaction.response.send_message(
                "Only the moderator who requested this batch can confirm it.", ephemeral=True
            )
            return
        if self.bot.database is None:
            await interaction.response.send_message("Database is unavailable.", ephemeral=True)
            self.stop()
            return
        await interaction.response.defer(ephemeral=True)
        button.disabled = True
        for child in self.children:
            child.disabled = True
        results: list[str] = []
        for target in self.targets:
            try:
                async with self.bot.database.session() as session:
                    case = await ModerationService(session).execute(
                        self.guild, self.actor, target, "ban", self.reason
                    )
                results.append(f"OK · {target} · Case #{case.case_number}")
            except ModerationError as exc:
                results.append(f"Skipped · {target} · {exc}")
            except Exception:
                log.exception("Massban failed for target ID %s.", target.id)
                results.append(f"Error · {target} · unexpected internal error")
        self.stop()
        await interaction.followup.send(
            "**Massban results**\\n" + "\\n".join(results), ephemeral=True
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
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content="Massban cancelled.", view=self
        )


@app_commands.command(name="massban", description="Ban up to five members after explicit confirmation.")
@app_commands.guild_only()
@app_commands.describe(
    member_ids="Comma-separated server member IDs (maximum 5)",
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
    raw_ids = [item.strip() for item in member_ids.split(",") if item.strip()]
    if not raw_ids or len(raw_ids) > 5 or any(not item.isdecimal() for item in raw_ids):
        await interaction.response.send_message(
            "Provide between 1 and 5 comma-separated numeric member IDs.", ephemeral=True
        )
        return
    ids = [int(item) for item in raw_ids]
    if len(set(ids)) != len(ids):
        await interaction.response.send_message("Duplicate member IDs are not allowed.", ephemeral=True)
        return
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > 1000:
        await interaction.response.send_message("Reason must contain 1–1000 characters.", ephemeral=True)
        return
    try:
        async with client.database.session() as session:
            subject = Subject(
                guild_id=interaction.guild.id,
                user_id=interaction.user.id,
                is_guild_owner=(interaction.user.id == interaction.guild.owner_id),
            )
            decision = await RBACService(session).check(subject, "moderation.massban")
            if not decision.allowed:
                await interaction.response.send_message(
                    "Missing Calypsa permission: moderation.massban.", ephemeral=True
                )
                return
        targets: list[discord.Member] = []
        for user_id in ids:
            target = interaction.guild.get_member(user_id)
            if target is None:
                try:
                    target = await interaction.guild.fetch_member(user_id)
                except discord.NotFound:
                    await interaction.response.send_message(
                        f"Member ID {user_id} is not in this server.", ephemeral=True
                    )
                    return
            targets.append(target)
    except Exception:
        log.exception("Could not prepare massban confirmation.")
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Could not prepare the massban request.", ephemeral=True
            )
        return
    preview = "\\n".join(f"• {target} (ID: {target.id})" for target in targets)
    view = MassbanConfirmView(client, interaction.guild, interaction.user, targets, clean_reason)
    await interaction.response.send_message(
        f"**Confirm massban of {len(targets)} member(s)?**\\n{preview}\\n"
        f"Reason: {clean_reason}\\nThis confirmation expires in 60 seconds.",
        view=view,
        ephemeral=True,
    )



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
    client, _actor, subject = context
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
        await interaction.followup.send("\\n".join(lines), ephemeral=True)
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
@app_commands.describe(role_id="Calypsa role ID", permission="Permission key such as moderation.warn", enabled="True to grant, false to remove")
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
        await interaction.followup.send(f"Moderation blocked: {exc}", ephemeral=True)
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
        "**Moderation statistics**\\n" + "\\n".join(lines), ephemeral=True
    )


@app_commands.command(name="ping", description="Check whether Calypsa is responsive.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(interaction.client.latency * 1000)
    await interaction.response.send_message(f"Pong! Gateway latency: **{latency_ms} ms**", ephemeral=True)

def register_core_commands(bot: CalypsaBot) -> None:
    for command in (ping, warn_command, timeout_command, mute_command, kick_command, ban_command, softban_command, case_command, modstats_command, massban_command):
        bot.tree.add_command(command)
    bot.tree.add_command(role_group)
