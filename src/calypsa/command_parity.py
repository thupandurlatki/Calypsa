"""Slash-command parity for Calypsa features exposed through prefix commands."""
from __future__ import annotations

import asyncio
import io
import logging
from datetime import UTC, datetime, timedelta

import discord
from discord import app_commands
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from calypsa.community import CommunityService
from calypsa.poll_message_utils import build_closed_poll_embeds, mark_unconfirmed_poll_message
from calypsa.community_workflows import CommunityWorkflowService
from calypsa.ticket_panels import deactivate_ticket_panel, format_ticket_panel_inventory, publish_ticket_panel
from calypsa.ticket_history import format_closed_ticket_inventory
from calypsa.ticket_stats import format_ticket_configuration, format_ticket_operations_summary
from calypsa.ticket_finalization import TicketChannelFinalizationView, resolve_closed_ticket_channel
from calypsa.ticket_transcripts import build_ticket_transcript
from calypsa.moderation_blacklist import ModerationBlacklistService
from calypsa.moderation import ModerationError, ModerationService
from calypsa.models import CommunityTicket
from calypsa.rbac import RBACService, Subject
from calypsa.role_lifecycle import (
    RoleLifecycleError, RoleLifecycleService, discord_role_outcome_is_ambiguous,
    temporary_role_grant_is_safe,
)
from calypsa.security import QuarantineError, QuarantineService
from calypsa.security_monitor import SecurityError, SecurityService
from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService, recovery_outcome_is_ambiguous, restore_structure_snapshot, validate_recovery_preconditions, validate_recovery_resolution
from calypsa.scheduler import SchedulerError, SchedulerService, parse_schedule_time
from calypsa.info_commands import (
    channel_info_embed, member_count_embed, role_info_embed,
    server_info_embed, user_info_embed,
)

log = logging.getLogger(__name__)


async def _context(
    interaction: discord.Interaction,
    permission: str | None = None,
    *,
    already_deferred: bool = False,
):
    """Resolve guild/database context; set already_deferred only after response.defer()."""
    response_done = getattr(interaction.response, "is_done", None)
    deferred = already_deferred or bool(
        response_done() if callable(response_done) else response_done
    )

    async def deny(message: str) -> None:
        if deferred:
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    guild = interaction.guild
    actor = interaction.user
    bot = interaction.client
    if guild is None or not isinstance(actor, discord.Member):
        await deny("This command can only be used in a server.")
        return None
    database = getattr(bot, "database", None)
    if database is None:
        await deny("Database is unavailable.")
        return None
    if permission:
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        async with database.session() as session:
            allowed = (await RBACService(session).check(subject, permission)).allowed
        if not allowed:
            await deny(f"Missing Calypsa permission: {permission}.")
            return None
    return bot, database, guild, actor


def _role_ok(guild: discord.Guild, role: discord.Role) -> str | None:
    if role.guild.id != guild.id or role.is_default() or role.managed:
        return "Choose a normal, unmanaged role from this server."
    if guild.me is None or role >= guild.me.top_role:
        return "The role must be below Calypsa's highest role."
    return None


# Quarantine
quarantine_group = app_commands.Group(name="quarantine", description="Configure account-age screening and release members.")


@quarantine_group.command(name="setup", description="Enable account-age screening with a quarantine role.")
@app_commands.describe(role="Role assigned to newly joined young accounts", minimum_age_days="Account age threshold (1–365 days)")
async def quarantine_setup(interaction: discord.Interaction, role: discord.Role, minimum_age_days: app_commands.Range[int, 1, 365] = 7):
    ctx = await _context(interaction, "automod.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            settings = await QuarantineService(session).configure(guild, actor, role, minimum_age_days)
        await interaction.response.send_message(
            f"Account-age screening enabled: accounts younger than **{settings.min_account_age_days} days** receive {role.mention}.",
            ephemeral=True,
        )
    except QuarantineError as exc:
        await interaction.response.send_message(f"Setup denied: {exc}", ephemeral=True)


@quarantine_group.command(name="release", description="Release a member from account-age quarantine.")
async def quarantine_release(interaction: discord.Interaction, member: discord.Member):
    ctx = await _context(interaction, "automod.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            await QuarantineService(session).release(guild, actor, member)
        await interaction.response.send_message(f"Released {member.mention} from quarantine.", ephemeral=True)
    except QuarantineError as exc:
        await interaction.response.send_message(f"Release denied: {exc}", ephemeral=True)


@quarantine_group.command(name="disable", description="Disable account-age screening without releasing existing members.")
async def quarantine_disable(interaction: discord.Interaction):
    ctx = await _context(interaction, "automod.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            await QuarantineService(session).disable(guild, actor)
        await interaction.response.send_message("Account-age screening disabled. Existing quarantined members remain quarantined.", ephemeral=True)
    except QuarantineError as exc:
        await interaction.response.send_message(f"Action denied: {exc}", ephemeral=True)


# Security monitoring
security_group = app_commands.Group(name="security", description="Configure anti-raid, anti-nuke, honeypot and allowlist controls.")
security_allow_group = app_commands.Group(name="allow", description="Manage trusted security allowlist entries.")
security_group.add_command(security_allow_group)
security_recovery_group = app_commands.Group(name="recovery", description="Preview and request safe recovery of deleted server structures.")
security_group.add_command(security_recovery_group)


@security_group.command(name="status", description="Show security monitoring configuration.")
async def security_status(interaction: discord.Interaction):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session:
        settings = await SecurityService(session).get_settings(guild.id)
    if settings is None:
        await interaction.response.send_message("Security monitoring is not configured. All protections are disabled by default.", ephemeral=True)
        return
    embed = discord.Embed(title="Calypsa Security Status", color=discord.Color.blurple())
    embed.add_field(name="Anti-Raid", value=f"{'Enabled' if settings.raid_enabled else 'Disabled'} · {settings.raid_join_threshold} joins / {settings.raid_window_seconds}s", inline=False)
    embed.add_field(name="Anti-Nuke", value=f"{'Enabled' if settings.anti_nuke_enabled else 'Disabled'} · {settings.nuke_action_threshold} actions / {settings.nuke_window_seconds}s", inline=False)
    embed.add_field(name="Honeypot", value=f"<#{settings.honeypot_channel_id}>" if settings.honeypot_channel_id else "Disabled")
    embed.add_field(name="Alert channel", value=f"<#{settings.alert_channel_id}>" if settings.alert_channel_id else "Not configured")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@security_group.command(name="raid", description="Enable or disable join-burst detection.")
@app_commands.describe(enabled="Enable anti-raid detection", threshold="Join count threshold", window_seconds="Detection window in seconds")
async def security_raid(interaction: discord.Interaction, enabled: bool, threshold: app_commands.Range[int, 2, 100] = 8, window_seconds: app_commands.Range[int, 5, 300] = 10):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            settings = await SecurityService(session).configure_raid(guild.id, actor.id, enabled=enabled, threshold=threshold, window=window_seconds)
        await interaction.response.send_message(f"Anti-raid {'enabled' if settings.raid_enabled else 'disabled'} · {settings.raid_join_threshold} joins / {settings.raid_window_seconds}s.", ephemeral=True)
    except SecurityError as exc:
        await interaction.response.send_message(f"Configuration rejected: {exc}", ephemeral=True)


@security_group.command(name="nuke", description="Enable or disable anti-nuke audit-log alerts.")
@app_commands.describe(enabled="Enable anti-nuke detection", threshold="Action threshold", window_seconds="Detection window in seconds")
async def security_nuke(interaction: discord.Interaction, enabled: bool, threshold: app_commands.Range[int, 2, 50] = 3, window_seconds: app_commands.Range[int, 5, 300] = 10):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            settings = await SecurityService(session).configure_anti_nuke(guild.id, actor.id, enabled=enabled, threshold=threshold, window=window_seconds)
        await interaction.response.send_message(f"Anti-nuke {'enabled' if settings.anti_nuke_enabled else 'disabled'} · {settings.nuke_action_threshold} actions / {settings.nuke_window_seconds}s.", ephemeral=True)
    except SecurityError as exc:
        await interaction.response.send_message(f"Configuration rejected: {exc}", ephemeral=True)


@security_group.command(name="alert", description="Set or clear the security alert destination.")
async def security_alert(interaction: discord.Interaction, channel: discord.TextChannel | None = None):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if channel and not channel.permissions_for(guild.me).send_messages:
        await interaction.response.send_message("Calypsa cannot send messages in that channel.", ephemeral=True); return
    async with db.session() as session:
        await SecurityService(session).set_alert_channel(guild.id, actor.id, channel.id if channel else None)
    await interaction.response.send_message(f"Security alerts set to {channel.mention}." if channel else "Security alert delivery disabled.", ephemeral=True)


@security_group.command(name="honeypot", description="Set or clear the honeypot channel.")
async def security_honeypot(interaction: discord.Interaction, channel: discord.TextChannel | None = None):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if channel and not channel.permissions_for(guild.me).manage_messages:
        await interaction.response.send_message("Calypsa needs Manage Messages in that channel.", ephemeral=True); return
    async with db.session() as session:
        await SecurityService(session).set_honeypot_channel(guild.id, actor.id, channel.id if channel else None)
    await interaction.response.send_message(f"Honeypot set to {channel.mention}." if channel else "Honeypot disabled.", ephemeral=True)


@security_allow_group.command(name="add", description="Add a member to the security allowlist.")
async def security_allow_add(interaction: discord.Interaction, member: discord.Member, reason: str = "Trusted member"):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if member.bot or member.id == guild.owner_id:
        await interaction.response.send_message("Bots and the server owner do not need an allowlist entry.", ephemeral=True); return
    try:
        async with db.session() as session:
            await SecurityService(session).add_allowlist(guild.id, member.id, actor.id, reason)
        await interaction.response.send_message(f"Added {member.mention} to the security allowlist.", ephemeral=True)
    except SecurityError as exc:
        await interaction.response.send_message(f"Allowlist update rejected: {exc}", ephemeral=True)


@security_allow_group.command(name="remove", description="Remove a member from the security allowlist.")
async def security_allow_remove(interaction: discord.Interaction, member: discord.Member):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        removed = await SecurityService(session).remove_allowlist(guild.id, member.id, actor.id)
    await interaction.response.send_message("Allowlist entry removed." if removed else "Member was not on the allowlist.", ephemeral=True)


@security_group.command(name="incidents", description="View recent security incidents.")
@app_commands.describe(limit="Number of incidents to show (1–25)")
async def security_incidents(interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 10):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session:
        items = await SecurityService(session).recent_incidents(guild.id, limit)
    if not items:
        await interaction.response.send_message("No security incidents have been recorded.", ephemeral=True); return
    lines = [f"**#{x.id} {x.event_type}** · {f'<@{x.actor_id}>' if x.actor_id else 'System'}" + (f" · target <@{x.target_id}>" if x.target_id else "") for x in items]
    await interaction.response.send_message("\n".join(lines), ephemeral=True)




@security_recovery_group.command(name="list", description="List recent deleted channel and role snapshots.")
@app_commands.describe(limit="Number of snapshots to show (1–25)")
async def security_recovery_list(interaction: discord.Interaction, limit: app_commands.Range[int, 1, 25] = 10):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session:
        snapshots = await StructureRecoveryService(session).recent(guild.id, limit)
    if not snapshots:
        await interaction.response.send_message("No recoverable deleted-structure snapshots are available.", ephemeral=True)
        return
    lines = []
    for item in snapshots:
        name = str(item.payload.get("name", "unnamed"))
        actor = f"<@{item.actor_id}>" if item.actor_id else "Unknown/system"
        stamp = discord.utils.format_dt(item.created_at, style="R") if item.created_at else "unknown time"
        lines.append(f"**Snapshot #{item.id}** · {item.structure_type} · {name} (old ID {item.structure_id}) · status {item.status} · {actor} · {stamp}")
    await interaction.response.send_message("\n".join(lines)[:1900], ephemeral=True)


@security_recovery_group.command(name="preview", description="Preview a deleted structure snapshot without changing the server.")
@app_commands.describe(snapshot_id="Snapshot ID from security recovery list")
async def security_recovery_preview(interaction: discord.Interaction, snapshot_id: app_commands.Range[int, 1, 2147483647]):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            preview = await StructureRecoveryService(session).preview(guild.id, snapshot_id)
        warnings = validate_recovery_preconditions(guild, actor, preview)
    except StructureRecoveryError as exc:
        await interaction.response.send_message(f"Recovery preview rejected: {exc}", ephemeral=True)
        return
    payload = preview["payload"]
    warning_text = "\n".join(f"• {item}" for item in warnings) if warnings else "No missing role/category references detected."
    await interaction.response.send_message(
        f"**Recovery preview #{snapshot_id}** · {preview['structure_type']} · {payload.get('name', 'unnamed')} "
        f"(old ID {preview['structure_id']}). No changes have been made.\n{warning_text}",
        ephemeral=True,
    )


@security_recovery_group.command(name="resolve", description="Reconcile a recovery attempt left in progress after a process interruption.")
@app_commands.choices(resolution=[
    app_commands.Choice(name="Mark recovered", value="recovered"),
    app_commands.Choice(name="Release for a new request", value="release"),
])
@app_commands.describe(
    snapshot_id="Snapshot ID from security recovery list",
    resolution="Mark an existing resource recovered or release the snapshot",
    value="For recovered, enter the new resource ID; for release, enter RELEASE-<snapshot_id>",
)
async def security_recovery_resolve(
    interaction: discord.Interaction,
    snapshot_id: app_commands.Range[int, 1, 2147483647],
    resolution: app_commands.Choice[str],
    value: str,
):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    try:
        if resolution.value == "recovered":
            if not value.isdigit() or int(value) <= 0:
                raise StructureRecoveryError("New structure ID must be a positive numeric Discord ID.")
            new_id, confirmation = int(value), None
        else:
            new_id, confirmation = None, value
        async with db.session() as session:
            service = StructureRecoveryService(session)
            snapshot = await service.get_recovering_snapshot(guild.id, snapshot_id)
            resolved_id = validate_recovery_resolution(
                guild, snapshot, resolution=resolution.value,
                new_structure_id=new_id, confirmation=confirmation,
            )
            result = await service.resolve_recovery_state(
                guild.id, snapshot_id, actor.id, resolution=resolution.value,
                new_structure_id=resolved_id,
            )
    except StructureRecoveryError as exc:
        await interaction.followup.send(f"Recovery state resolution rejected: {exc}", ephemeral=True)
        return
    if result.status == "recovered":
        await interaction.followup.send(f"Snapshot #{snapshot_id} marked recovered using resource ID {resolved_id}.", ephemeral=True)
    else:
        await interaction.followup.send(f"Snapshot #{snapshot_id} released for a new recovery request.", ephemeral=True)


@security_recovery_group.command(name="confirm", description="Restore one deleted structure using your one-time authorization token.")
@app_commands.describe(token="One-time token returned by security recovery request")
async def security_recovery_confirm(interaction: discord.Interaction, token: str):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    try:
        async with db.session() as session:
            service = StructureRecoveryService(session)
            snapshot, _ = await service.inspect_request(guild.id, actor.id, token)
            preview = await service.preview(guild.id, snapshot.id)
            warnings = validate_recovery_preconditions(guild, actor, preview)
            snapshot = await service.consume_request(guild.id, actor.id, token)
    except StructureRecoveryError as exc:
        await interaction.followup.send(f"Recovery confirmation rejected: {exc}", ephemeral=True)
        return
    reason = f"Calypsa structure recovery snapshot #{snapshot.id} requested by {actor.id}"
    try:
        restored, restore_warnings = await restore_structure_snapshot(guild, snapshot, reason=reason)
    except Exception as exc:
        outcome_unknown = recovery_outcome_is_ambiguous(exc)
        async with db.session() as session:
            await StructureRecoveryService(session).record_failure(
                guild.id, snapshot.id, actor.id, str(exc),
                outcome_unknown=outcome_unknown,
            )
        if outcome_unknown:
            await interaction.followup.send(
                "Discord did not confirm whether the structure was recreated. "
                "The snapshot remains locked for recovery; do not request it again. "
                "An administrator must inspect the server and reconcile the snapshot. "
                f"Diagnostic: {type(exc).__name__}.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Discord rejected the recovery before creating the structure. "
                "The snapshot is available for a new authorization request.",
                ephemeral=True,
            )
        return
    combined_warnings = warnings + restore_warnings
    try:
        async with db.session() as session:
            await StructureRecoveryService(session).mark_recovered(
                guild.id, snapshot.id, actor.id, restored.id, warnings=combined_warnings,
            )
    except Exception:
        log.exception("Structure snapshot %s was recreated but recovery finalization failed.", snapshot.id)
        await interaction.followup.send(
            f"The structure was recreated as {restored.id}, but recovery tracking could not be finalized. "
            "Do not retry this snapshot; an administrator must reconcile its recovery state.",
            ephemeral=True,
        )
        return
    warning_text = "\n".join(f"• {item}" for item in combined_warnings) if combined_warnings else "All supported saved settings were restored."
    await interaction.followup.send(
        f"Structure snapshot #{snapshot.id} restored successfully as {restored.mention}.\n{warning_text}",
        ephemeral=True,
    )


@security_recovery_group.command(name="request", description="Create a short-lived, actor-bound recovery authorization.")
@app_commands.describe(snapshot_id="Snapshot ID from security recovery list")
async def security_recovery_request(interaction: discord.Interaction, snapshot_id: app_commands.Range[int, 1, 2147483647]):
    ctx = await _context(interaction, "security.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            service = StructureRecoveryService(session)
            preview = await service.preview(guild.id, snapshot_id)
            warnings = validate_recovery_preconditions(guild, actor, preview)
            token, expires_at = await service.create_request(guild.id, snapshot_id, actor.id)
    except StructureRecoveryError as exc:
        await interaction.response.send_message(f"Recovery request rejected: {exc}", ephemeral=True)
        return
    warning_text = "\n".join(f"• {item}" for item in warnings) if warnings else "No missing role/category references detected."
    await interaction.response.send_message(
        f"One-time recovery authorization for snapshot #{snapshot_id}: {token}\n"
        f"Expires {discord.utils.format_dt(expires_at, style='R')}. No server changes have been made.\n{warning_text}",
        ephemeral=True,
    )


# Discord role lifecycle
roles_group = app_commands.Group(name="roles", description="Configure autoroles, reaction roles, temporary roles and persistent member-role snapshots.")
roles_reaction_group = app_commands.Group(name="reaction", description="Manage reaction-role mappings.")
roles_persist_group = app_commands.Group(name="persist", description="Manage per-member persistent role assignments.")
roles_snapshots_group = app_commands.Group(name="snapshots", description="Manage saved member role snapshots on departure and rejoin.")
roles_group.add_command(roles_reaction_group)
roles_group.add_command(roles_persist_group)
roles_group.add_command(roles_snapshots_group)

async def _persistent_roles_context(interaction: discord.Interaction):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None:
        return None
    _, _, guild, _ = ctx
    me = guild.me
    if me is None or not me.guild_permissions.manage_roles:
        await interaction.response.send_message("Calypsa needs the Manage Roles permission.", ephemeral=True)
        return None
    return ctx


@roles_snapshots_group.command(name="status", description="Show persistent-role settings and stored snapshot count.")
async def roles_persist_status(interaction: discord.Interaction):
    ctx = await _persistent_roles_context(interaction)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        service = RoleLifecycleService(session)
        settings = await service.get_persistent_role_settings(guild.id)
        count = await service.persistent_role_snapshot_count(guild.id)
    enabled = bool(settings and settings.enabled)
    await interaction.response.send_message(
        f"Persistent roles are {'enabled' if enabled else 'disabled'}. Stored member snapshots: {count}.",
        ephemeral=True,
    )


@roles_snapshots_group.command(name="enable", description="Capture safe member roles on departure and restore them on rejoin.")
async def roles_persist_enable(interaction: discord.Interaction):
    ctx = await _persistent_roles_context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    async with db.session() as session:
        await RoleLifecycleService(session).configure_persistent_roles(guild.id, actor.id, enabled=True)
    await interaction.response.send_message(
        "Persistent roles enabled. Safe member roles will be captured on departure and restored on rejoin.",
        ephemeral=True,
    )


@roles_snapshots_group.command(name="disable", description="Stop capturing and restoring persistent member roles.")
async def roles_persist_disable(interaction: discord.Interaction):
    ctx = await _persistent_roles_context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    async with db.session() as session:
        await RoleLifecycleService(session).configure_persistent_roles(guild.id, actor.id, enabled=False)
    await interaction.response.send_message(
        "Persistent roles disabled. Existing snapshots are retained until restored or explicitly cleared.",
        ephemeral=True,
    )


@roles_snapshots_group.command(name="clear", description="Clear one member's stored persistent-role snapshot.")
async def roles_persist_clear(interaction: discord.Interaction, member_id: str):
    ctx = await _persistent_roles_context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    try:
        target_id = int(member_id)
        async with db.session() as session:
            removed = await RoleLifecycleService(session).clear_persistent_member_roles(
                guild.id, target_id, actor.id,
            )
    except (ValueError, RoleLifecycleError):
        await interaction.response.send_message("Member ID must be a positive numeric Discord ID.", ephemeral=True)
        return
    await interaction.response.send_message(
        "Persistent role snapshot cleared." if removed else "No persistent role snapshot was found for that member.",
        ephemeral=True,
    )




@roles_group.command(name="autorole", description="Set or disable the automatic role for new members.")
async def roles_autorole(interaction: discord.Interaction, role: discord.Role | None = None):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    me = guild.me
    if me is None or not me.guild_permissions.manage_roles:
        await interaction.response.send_message("Calypsa needs the Manage Roles permission.", ephemeral=True); return
    if role is None:
        async with db.session() as session:
            removed = await RoleLifecycleService(session).clear_autorole(guild.id, actor.id)
        await interaction.response.send_message("Autorole disabled." if removed else "No autorole is configured.", ephemeral=True); return
    error = _role_ok(guild, role)
    if error:
        await interaction.response.send_message(error, ephemeral=True); return
    async with db.session() as session:
        await RoleLifecycleService(session).set_autorole(guild.id, role.id, actor.id)
    await interaction.response.send_message(f"New human members will receive {role.mention}.", ephemeral=True)


@roles_persist_group.command(name="add", description="Persist a role for a member after they leave and rejoin.")
async def roles_persist_add(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    if member.guild.id != guild.id:
        await interaction.response.send_message("Choose a member from this server.", ephemeral=True)
        return
    error = _role_ok(guild, role)
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return
    if actor.id != guild.owner_id and role >= actor.top_role:
        await interaction.response.send_message("You cannot persist a role equal to or higher than your highest role.", ephemeral=True)
        return
    async with db.session() as session:
        await RoleLifecycleService(session).add_persisted_role(guild.id, member.id, role.id, actor.id)
    await interaction.response.send_message(f"{role.mention} will be restored for {member.mention} when they rejoin this server.", ephemeral=True)

@roles_persist_group.command(name="remove", description="Stop restoring a persisted role for a member.")
async def roles_persist_remove(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    if member.guild.id != guild.id:
        await interaction.response.send_message("Choose a member from this server.", ephemeral=True)
        return
    error = _role_ok(guild, role)
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return
    async with db.session() as session:
        removed = await RoleLifecycleService(session).remove_persisted_role(guild.id, member.id, role.id, actor.id)
    await interaction.response.send_message("Persistent role removed." if removed else "That persistent role mapping was not found.", ephemeral=True)

@roles_persist_group.command(name="list", description="List the roles that will be restored for a member.")
async def roles_persist_list(interaction: discord.Interaction, member: discord.Member | None = None):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None:
        return
    _, db, guild, _actor = ctx
    target = member or interaction.user
    if not isinstance(target, discord.Member) or target.guild.id != guild.id:
        await interaction.response.send_message("Choose a member from this server.", ephemeral=True)
        return
    async with db.session() as session:
        records = await RoleLifecycleService(session).list_persisted_roles(guild.id, target.id, limit=100)
    if not records:
        await interaction.response.send_message(f"No persistent roles are configured for {target.mention}.", ephemeral=True)
        return
    lines = []
    for record in records:
        role = guild.get_role(record.role_id)
        lines.append(role.mention if role is not None else f"Unknown role `{record.role_id}`")
    await interaction.response.send_message(f"Persistent roles for {target.mention}: " + ", ".join(lines), ephemeral=True)
@roles_reaction_group.command(name="add", description="Configure a message reaction that grants a role.")
async def roles_reaction_add(interaction: discord.Interaction, message_id: str, emoji: str, role: discord.Role):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if not guild.me or not guild.me.guild_permissions.manage_roles:
        await interaction.response.send_message("Calypsa needs the Manage Roles permission.", ephemeral=True); return
    error = _role_ok(guild, role)
    if error:
        await interaction.response.send_message(error, ephemeral=True); return
    try:
        mid = int(message_id)
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Run this command in the channel containing the target message.")
        message = await channel.fetch_message(mid)
        # Do not seed a visible reaction on an interactive panel: its
        # raw-reaction event already belongs to the panel's persisted options.
        async with db.session() as session:
            await RoleLifecycleService(session).validate_legacy_reaction_target(
                guild.id, message.id,
            )
        await message.add_reaction(emoji)
        async with db.session() as session:
            await RoleLifecycleService(session).add_reaction_role(guild.id, channel.id, mid, emoji, role.id, actor.id)
        await interaction.response.send_message(f"Reaction {emoji} now grants {role.mention}.", ephemeral=True)
    except (ValueError, discord.NotFound, discord.Forbidden, discord.HTTPException, RoleLifecycleError) as exc:
        await interaction.response.send_message(f"Reaction-role setup failed: {exc}", ephemeral=True)


@roles_reaction_group.command(name="remove", description="Remove a reaction-role mapping.")
async def roles_reaction_remove(interaction: discord.Interaction, message_id: str, emoji: str):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        mid = int(message_id)
        async with db.session() as session:
            removed = await RoleLifecycleService(session).remove_reaction_role(guild.id, mid, emoji, actor.id)
        await interaction.response.send_message("Reaction-role mapping removed." if removed else "Reaction-role mapping not found.", ephemeral=True)
    except ValueError:
        await interaction.response.send_message("Message ID must be numeric.", ephemeral=True)


@roles_group.command(name="temp", description="Grant a role temporarily (1 minute to 30 days).")
async def roles_temp(interaction: discord.Interaction, member: discord.Member, role: discord.Role, minutes: app_commands.Range[int, 1, 43200]):
    ctx = await _context(interaction, "roles.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if member.bot or member.id == guild.owner_id:
        await interaction.response.send_message("Temporary roles cannot be assigned to bots or the server owner.", ephemeral=True); return
    error = _role_ok(guild, role)
    if error:
        await interaction.response.send_message(error, ephemeral=True); return
    if actor.id != guild.owner_id and role >= actor.top_role:
        await interaction.response.send_message("You cannot assign a role equal to or higher than your highest role.", ephemeral=True); return
    if not guild.me or not guild.me.guild_permissions.manage_roles:
        await interaction.response.send_message("Calypsa needs the Manage Roles permission.", ephemeral=True); return
    async with db.session() as session:
        service = RoleLifecycleService(session)
        previous_expiry, previous_granted_by = await service.prepare_temporary_role_grant(
            guild.id, member.id, role.id,
        )
        if not temporary_role_grant_is_safe(
            already_has_role=(role in member.roles),
            existing_expiry=previous_expiry,
        ):
            await interaction.response.send_message(
                "Member already has this role without a tracked temporary expiry; "
                "refusing to schedule its removal.",
                ephemeral=True,
            )
            return
        record = await service.grant_temporary_role(
            guild.id, member.id, role.id, actor.id, timedelta(minutes=minutes),
        )
    try:
        await member.add_roles(role, reason=f"Temporary role granted by {actor} for {minutes} minutes")
    except (discord.Forbidden, discord.HTTPException) as exc:
        if not discord_role_outcome_is_ambiguous(exc):
            async with db.session() as session:
                await RoleLifecycleService(session).cancel_temporary_role_grant(
                    record.id, expected_expires_at=record.expires_at,
                    previous_expires_at=previous_expiry,
                    previous_granted_by=previous_granted_by,
                )
        if discord_role_outcome_is_ambiguous(exc):
            await interaction.response.send_message(
                "Discord's response was inconclusive. Calypsa kept the temporary-role expiry "
                "record so any role that may have been applied can still be removed automatically.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message("Discord rejected the role assignment.", ephemeral=True)
        return
    await interaction.response.send_message(f"Granted {role.mention} to {member.mention} until {discord.utils.format_dt(record.expires_at, style='R')}.", ephemeral=True)


# Community utilities
community_group = app_commands.Group(name="community", description="Configure community destinations and review suggestions.")
community_config_group = app_commands.Group(name="config", description="Configure community channel destinations.")
community_group.add_command(community_config_group)


@community_config_group.command(name="suggestions", description="Set the suggestion destination channel.")
async def community_config_suggestions(interaction: discord.Interaction, channel: discord.TextChannel):
    ctx = await _context(interaction, "community.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        await CommunityService(session).configure_channel(guild.id, actor.id, suggestions=channel.id)
    await interaction.response.send_message(f"Suggestion destination set to {channel.mention}.", ephemeral=True)


@community_config_group.command(name="reports", description="Set the member-report destination channel.")
async def community_config_reports(interaction: discord.Interaction, channel: discord.TextChannel):
    ctx = await _context(interaction, "community.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        await CommunityService(session).configure_channel(guild.id, actor.id, reports=channel.id)
    await interaction.response.send_message(f"Report destination set to {channel.mention}.", ephemeral=True)


@community_group.command(name="review", description="Review a community suggestion.")
@app_commands.choices(status=[app_commands.Choice(name=x.title(), value=x) for x in ("approved", "rejected", "considering")])
async def community_review(interaction: discord.Interaction, suggestion_id: int, status: app_commands.Choice[str]):
    ctx = await _context(interaction, "community.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            item = await CommunityService(session).review_suggestion(guild.id, suggestion_id, actor.id, status.value)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True); return
    if item is None:
        await interaction.response.send_message("Suggestion not found.", ephemeral=True); return
    channel = guild.get_channel(item.channel_id)
    if isinstance(channel, discord.TextChannel):
        try:
            message = await channel.fetch_message(item.message_id)
            embed = message.embeds[0] if message.embeds else discord.Embed(title=f"Suggestion #{item.id}", description=item.content)
            embed.color = {"approved": discord.Color.green(), "rejected": discord.Color.red(), "considering": discord.Color.gold()}[status.value]
            embed.set_footer(text=f"Status: {status.value.title()} · Reviewed by {actor}")
            await message.edit(embed=embed)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Could not update suggestion message %s.", item.message_id)
    await interaction.response.send_message(f"Suggestion **#{item.id}** marked **{status.value}**.", ephemeral=True)


@app_commands.command(name="invites", description="View confirmed invite stats for yourself or a member.")
@app_commands.guild_only()
@app_commands.describe(member="Another member (requires community.manage); leave empty to view your own stats")
async def invite_stats_command(
    interaction: discord.Interaction, member: discord.Member | None = None,
) -> None:
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    target = member or actor
    async with db.session() as session:
        if target.id != actor.id:
            subject = Subject(
                guild_id=guild.id, user_id=actor.id,
                is_guild_owner=(actor.id == guild.owner_id),
            )
            if not (await RBACService(session).check(subject, "community.manage")).allowed:
                await interaction.response.send_message(
                    "Missing Calypsa permission: community.manage to view another member's invite statistics.",
                    ephemeral=True,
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
    await interaction.response.send_message(embed=embed, ephemeral=True)


@app_commands.command(
    name="invite-leaderboard",
    description="Show the top ten inviters using confirmed invite tracking.",
)
@app_commands.guild_only()
async def invite_leaderboard_command(interaction: discord.Interaction) -> None:
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, _actor = ctx
    async with db.session() as session:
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
    await interaction.response.send_message(embed=embed, ephemeral=True)


@app_commands.command(name="suggest", description="Submit a community suggestion.")
async def suggest_command(interaction: discord.Interaction, content: str):
    ctx = await _context(interaction, "community.suggest")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        settings = await CommunityService(session).settings(guild.id)
    channel = guild.get_channel(settings.suggestion_channel_id) if settings and settings.suggestion_channel_id else None
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message("Suggestions are not configured for this server yet.", ephemeral=True); return
    embed = discord.Embed(title="New Community Suggestion", description=discord.utils.escape_mentions(content[:1500]), color=discord.Color.blurple())
    embed.add_field(name="Submitted by", value=f"{actor.mention} ({actor.id})")
    embed.set_footer(text="Pending review")
    try:
        posted = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        async with db.session() as session:
            item = await CommunityService(session).create_suggestion(guild.id, actor.id, channel.id, posted.id, content)
        embed.set_footer(text=f"Suggestion #{item.id} · Pending review")
        await posted.edit(embed=embed)
        await interaction.response.send_message(f"Suggestion **#{item.id}** submitted for staff review.", ephemeral=True)
    except Exception:
        log.exception("Could not submit community suggestion in guild %s.", guild.id)
        await interaction.response.send_message("The suggestion could not be submitted. Please try again later.", ephemeral=True)


@app_commands.command(name="report", description="Submit a report about a server member.")
async def report_command(interaction: discord.Interaction, member: discord.Member, reason: str):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.report", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    if member.bot or member.id == actor.id:
        await interaction.followup.send("You cannot report yourself or a bot account.", ephemeral=True)
        return
    async with db.session() as session:
        settings = await CommunityService(session).settings(guild.id)
    channel = guild.get_channel(settings.report_channel_id) if settings and settings.report_channel_id else None
    if not isinstance(channel, discord.TextChannel):
        await interaction.followup.send("Member reports are not configured for this server yet.", ephemeral=True)
        return
    embed = discord.Embed(title="Member Report", description=discord.utils.escape_mentions(reason[:1000]), color=discord.Color.orange())
    embed.add_field(name="Reporter", value=f"{actor.mention} ({actor.id})")
    embed.add_field(name="Reported member", value=f"{member.mention} ({member.id})")
    embed.add_field(name="Source channel", value=interaction.channel.mention if interaction.channel else "Unknown")
    posted = None
    try:
        posted = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        async with db.session() as session:
            item = await CommunityService(session).create_report(guild.id, actor.id, member.id, channel.id, posted.id, reason)
    except Exception:
        log.exception("Could not persist member report in guild %s.", guild.id)
        if posted is not None:
            failed_embed = discord.Embed.from_dict(embed.to_dict())
            failed_embed.set_footer(text="Not recorded · Please disregard")
            try:
                await posted.edit(embed=failed_embed)
            except discord.HTTPException:
                log.warning("Unrecorded report message in channel %s could not be marked.", channel.id)
        await interaction.followup.send("The report could not be recorded. Please try again later.", ephemeral=True)
        return

    embed.set_footer(text=f"Report #{item.id} · Open")
    try:
        await posted.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Report #%s was saved but its staff message footer could not be updated.", item.id)
        await interaction.followup.send(
            f"Your report **#{item.id}** was recorded, but the staff message status could not be updated.",
            ephemeral=True,
        )
        return
    await interaction.followup.send(f"Your report **#{item.id}** was sent to the staff team.", ephemeral=True)


@app_commands.command(
    name="report-resolve",
    description="Resolve a staff member report (requires community.manage).",
)
@app_commands.describe(report_id="The report number shown in the staff report message")
async def report_resolve_command(
    interaction: discord.Interaction,
    report_id: app_commands.Range[int, 1, 2_147_483_647],
):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    async with db.session() as session:
        item = await CommunityService(session).resolve_report(guild.id, report_id, actor.id)
    if item is None:
        await interaction.followup.send("Report not found.", ephemeral=True)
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
    await interaction.followup.send(response, ephemeral=True)


@app_commands.command(name="poll", description="Create a reaction poll with 2–10 options.")
@app_commands.describe(duration_minutes="Poll duration (1–10,080 minutes)", question="Poll question", options="Options separated by | (2–10)")
async def poll_command(interaction: discord.Interaction, duration_minutes: app_commands.Range[int, 1, 10080], question: str, options: str):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.poll", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    choices = [x.strip() for x in options.split("|") if x.strip()]
    if not 2 <= len(choices) <= 10 or len(question) > 250 or any(len(x) > 80 for x in choices):
        await interaction.followup.send(
            "Provide 2–10 options (each 1–80 characters); the question must be at most 250 characters.",
            ephemeral=True,
        )
        return
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.followup.send("Polls can only be created in a text channel.", ephemeral=True)
        return
    labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    ends = datetime.now(UTC) + timedelta(minutes=duration_minutes)
    embed = discord.Embed(
        title=question,
        description="\n".join(
            f"{labels[i]} {discord.utils.escape_markdown(option)}"
            for i, option in enumerate(choices)
        ),
        color=discord.Color.blurple(),
        timestamp=ends,
    )
    embed.set_footer(text=f"Poll by {actor} · Ends")
    message = None
    try:
        message = await interaction.channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        for emoji in labels[:len(choices)]:
            await message.add_reaction(emoji)
        async with db.session() as session:
            item = await CommunityService(session).create_poll(
                guild.id,
                interaction.channel_id,
                message.id,
                actor.id,
                question,
                choices,
                timedelta(minutes=duration_minutes),
            )
    except asyncio.CancelledError:
        if message is not None:
            try:
                await asyncio.shield(
                    mark_unconfirmed_poll_message(message, embed, channel_id=interaction.channel_id)
                )
            except asyncio.CancelledError:
                log.warning(
                    "Poll message compensation was cancelled while preserving the original cancellation in channel %s.",
                    interaction.channel_id,
                )
            except Exception:
                log.exception("Could not mark an unconfirmed poll message in channel %s.", interaction.channel_id)
        raise
    except Exception:
        log.exception("Could not persist poll in guild %s.", guild.id)
        if message is not None:
            await mark_unconfirmed_poll_message(message, embed, channel_id=interaction.channel_id)
        await interaction.followup.send(
            "Poll creation could not be confirmed. Check the channel before retrying.",
            ephemeral=True,
        )
        return
    embed.set_footer(text=f"Poll #{item.id} · Poll by {actor} · Ends")
    try:
        await message.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except Exception:
        log.exception("Poll #%s was saved but its initial footer could not be updated.", item.id)
        await interaction.followup.send(
            f"Poll **#{item.id}** was recorded, but its message footer could not be updated.",
            ephemeral=True,
        )
        return
    await interaction.followup.send(
        f"Poll **#{item.id}** created. It ends {discord.utils.format_dt(item.ends_at, style='R')}.",
        ephemeral=True,
    )


@app_commands.command(name="poll-results", description="View the current or frozen results of a poll.")
async def poll_results_command(interaction: discord.Interaction, poll_id: int):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, already_deferred=True)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        item = await CommunityService(session).poll(guild.id, poll_id)
    if item is None:
        await interaction.followup.send("Poll not found.", ephemeral=True)
        return
    labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    if item.final_results is not None:
        lines = [f"{labels[i]} **{option}** — {item.final_results[i]} vote(s)" for i, option in enumerate(item.options)]
        await interaction.followup.send(f"**Poll #{item.id} · Closed · Frozen results**\n" + "\n".join(lines), ephemeral=True)
        return
    channel = guild.get_channel(item.channel_id)
    if not isinstance(channel, discord.TextChannel):
        await interaction.followup.send("The poll channel is unavailable.", ephemeral=True)
        return
    try:
        message = await channel.fetch_message(item.message_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        await interaction.followup.send("The poll message is unavailable.", ephemeral=True)
        return
    counts = {str(r.emoji): max(0, r.count - 1) for r in message.reactions}
    lines = [f"{labels[i]} **{option}** — {counts.get(labels[i], 0)} vote(s)" for i, option in enumerate(item.options)]
    state = "Ended" if item.ends_at <= datetime.now(UTC) else "Open"
    await interaction.followup.send(f"**Poll #{item.id} · {state}**\n" + "\n".join(lines), ephemeral=True)


@app_commands.command(name="poll-close", description="Freeze a reaction poll; requires community.poll.")
@app_commands.describe(poll_id="Poll ID to close")
async def poll_close_command(interaction: discord.Interaction, poll_id: int):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.poll", already_deferred=True)
    if ctx is None: return
    _, db, guild, actor = ctx
    labels = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    async with db.session() as session:
        item = await CommunityService(session).poll(guild.id, poll_id)
    if item is None:
        await interaction.followup.send("Poll not found.", ephemeral=True); return
    if item.final_results is not None:
        await interaction.followup.send(f"Poll **#{item.id}** is already closed; frozen results are unchanged.", ephemeral=True); return
    channel = guild.get_channel(item.channel_id)
    if not isinstance(channel, discord.TextChannel):
        await interaction.followup.send("The poll channel is unavailable.", ephemeral=True); return
    try:
        message = await channel.fetch_message(item.message_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        await interaction.followup.send("The poll message is unavailable; the poll was not closed.", ephemeral=True); return
    counts = [max(0, next((reaction.count - 1 for reaction in message.reactions if str(reaction.emoji) == labels[i]), 0)) for i in range(len(item.options))]
    try:
        async with db.session() as session:
            closed = await CommunityService(session).close_poll(guild.id, poll_id, actor.id, counts)
    except Exception:
        log.exception("Could not persist closure for poll #%s in guild %s.", poll_id, guild.id)
        await interaction.followup.send(
            "Poll closure could not be confirmed. Check the poll's frozen results before retrying.",
            ephemeral=True,
        )
        return
    if closed is None:
        await interaction.followup.send("Poll not found.", ephemeral=True); return
    if closed.final_results != counts:
        await interaction.followup.send(f"Poll **#{closed.id}** was already closed; existing frozen results were preserved.", ephemeral=True); return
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
    await interaction.followup.send(response, ephemeral=True)


@app_commands.command(name="afk", description="Set your AFK status.")
async def afk_command(interaction: discord.Interaction, reason: str = "AFK"):
    ctx = await _context(interaction)
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        item = await CommunityService(session).set_afk(guild.id, actor.id, reason)
    await interaction.response.send_message(f"You are now AFK: **{discord.utils.escape_markdown(item.reason)}**", ephemeral=True)


# Giveaways and tickets
giveaway_group = app_commands.Group(name="giveaway", description="Create giveaways and reroll winners.")
ticket_group = app_commands.Group(name="ticket", description="Configure and manage private support tickets.")


@giveaway_group.command(name="start", description="Start a reaction-based giveaway.")
async def giveaway_start(interaction: discord.Interaction, minutes: app_commands.Range[int, 1, 43200], winners: app_commands.Range[int, 1, 10], prize: str):
    ctx = await _context(interaction, "community.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if not prize.strip() or len(prize) > 200:
        await interaction.response.send_message("Prize must contain 1–200 characters.", ephemeral=True); return
    ends = datetime.now(UTC) + timedelta(minutes=minutes)
    embed = discord.Embed(title="🎉 Giveaway", description=f"**Prize:** {discord.utils.escape_markdown(prize)}\nReact with 🎉 to enter!\n**Winners:** {winners}", color=discord.Color.gold(), timestamp=ends)
    embed.set_footer(text=f"Hosted by {actor} · Ends")
    try:
        message = await interaction.channel.send(embed=embed)
        await message.add_reaction("🎉")
        async with db.session() as session:
            item = await CommunityWorkflowService(session).create_giveaway(guild.id, interaction.channel_id, message.id, actor.id, prize, winners, timedelta(minutes=minutes))
        await interaction.response.send_message(f"Giveaway **#{item.id}** created. It ends {discord.utils.format_dt(item.ends_at, style='R')}.", ephemeral=True)
    except Exception:
        log.exception("Giveaway creation failed in guild %s.", guild.id)
        await interaction.response.send_message("The giveaway could not be created. Please try again.", ephemeral=True)


@giveaway_group.command(name="reroll", description="Draw new winners, excluding all previous winners.")
async def giveaway_reroll(interaction: discord.Interaction, giveaway_id: int):
    ctx = await _context(interaction, "community.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session:
        service = CommunityWorkflowService(session)
        item = await service.giveaway(guild.id, giveaway_id)
        if item is None or item.ended_at is None:
            await interaction.response.send_message("Completed giveaway not found.", ephemeral=True); return
        winners = await service.draw(item, reroll=True)
    if not winners:
        await interaction.response.send_message("No eligible entrants remain for a reroll.", ephemeral=True); return
    await interaction.response.send_message("🎉 New winner(s): " + ", ".join(f"<@{uid}>" for uid in winners), allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))


@ticket_group.command(name="setup", description="Configure ticket category, staff role and optional transcript channel.")
async def ticket_setup(interaction: discord.Interaction, category: discord.CategoryChannel, staff_role: discord.Role, transcript_channel: discord.TextChannel | None = None):
    ctx = await _context(interaction, "community.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    if staff_role.is_default() or staff_role.managed:
        await interaction.response.send_message("Choose a normal, unmanaged staff role.", ephemeral=True); return
    async with db.session() as session:
        await CommunityWorkflowService(session).configure_tickets(guild.id, actor.id, category.id, staff_role.id, transcript_channel.id if transcript_channel else None)
    await interaction.response.send_message("Ticket settings saved.", ephemeral=True)


@ticket_group.command(name="config", description="Show the current ticket routing configuration.")
async def ticket_config(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        settings = await CommunityWorkflowService(session).ticket_settings(guild.id)
    await interaction.followup.send(embed=format_ticket_configuration(settings), ephemeral=True)


@ticket_group.command(name="panel", description="Publish a persistent button for members to open private tickets.")
async def ticket_panel(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    bot, db, guild, actor = ctx
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.followup.send("Publish ticket panels in a server text channel.", ephemeral=True)
        return
    try:
        message, panel_id, error = await publish_ticket_panel(db, guild, actor, interaction.channel)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    if panel_id is None:
        await interaction.followup.send(error or "The panel could not be activated. The posted message was left inert.", ephemeral=True)
        return
    audit_event = getattr(bot, "_audit_event", None)
    if callable(audit_event):
        try:
            await audit_event(
                guild, "ticket_panel_published", actor_id=actor.id,
                channel_id=interaction.channel.id, resource_type="community_ticket_panel",
                resource_id=panel_id, details={"panel_id": panel_id, "message_id": message.id},
            )
        except Exception:
            log.exception("Could not audit ticket panel publication in guild %s.", guild.id)
    await interaction.followup.send(
        f"Ticket panel **#{panel_id}** published in {interaction.channel.mention}.",
        ephemeral=True,
    )


@ticket_group.command(name="panel-disable", description="Deactivate a published ticket panel without deleting its message.")
@app_commands.describe(panel_id="Ticket panel ID returned when the panel was published")
async def ticket_panel_disable(interaction: discord.Interaction, panel_id: app_commands.Range[int, 1, 2_147_483_647]):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    bot, db, guild, actor = ctx
    try:
        result = await deactivate_ticket_panel(db, guild, panel_id)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    panel_id, was_active, message_updated = result
    if panel_id is None:
        await interaction.followup.send("Ticket panel not found in this server.", ephemeral=True)
        return
    if was_active:
        audit_event = getattr(bot, "_audit_event", None)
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
        await interaction.followup.send(f"Ticket panel **#{panel_id}** is now disabled. Its message was retained.", ephemeral=True)
    else:
        await interaction.followup.send(
            f"Ticket panel **#{panel_id}** is disabled in the database; its Discord message could not be updated. The button cannot open tickets, and the message was retained.",
            ephemeral=True,
        )


@ticket_group.command(name="panels", description="List published ticket panels, optionally filtered by activation state.")
@app_commands.describe(
    limit="Maximum number of ticket panels to show (1–25)",
    page="Page number (1–1000); keep limit unchanged while paging",
    status="Show all, active-only or inactive-only panels",
)
@app_commands.choices(status=[
    app_commands.Choice(name="All", value="all"),
    app_commands.Choice(name="Active", value="active"),
    app_commands.Choice(name="Inactive", value="inactive"),
])
async def ticket_panels_list(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 1, 25] = 10,
    page: app_commands.Range[int, 1, 1000] = 1,
    status: str = "all",
):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        panels, has_more = await CommunityWorkflowService(session).list_ticket_panels_page(
            guild.id, limit, page, status,
        )
    await interaction.followup.send(
        format_ticket_panel_inventory(panels, page=page, limit=limit, has_more=has_more, status=status),
        ephemeral=True,
    )


@ticket_group.command(name="list", description="List open tickets, optionally filtered by opener.")
@app_commands.describe(
    limit="Maximum number of open tickets to show (1–25)",
    page="Page number (1–1000); keep limit unchanged while paging",
    member="Only show tickets opened by this member",
)
async def ticket_list(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 1, 25] = 10,
    page: app_commands.Range[int, 1, 1000] = 1,
    member: discord.Member | None = None,
):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        tickets, has_more = await CommunityWorkflowService(session).list_open_tickets_page(
            guild.id, limit, page, member.id if member is not None else None,
        )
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
    await interaction.followup.send(embed=embed, ephemeral=True)


@ticket_group.command(name="history", description="List closed tickets for staff without exposing transcripts.")
@app_commands.describe(
    limit="Maximum number of closed tickets to show (1–25)",
    page="Page number (1–1000); keep limit unchanged while paging",
    member="Only show tickets opened by this member",
)
async def ticket_history_list(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 1, 25] = 10,
    page: app_commands.Range[int, 1, 1000] = 1,
    member: discord.Member | None = None,
):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    try:
        async with db.session() as session:
            tickets, has_more = await CommunityWorkflowService(session).list_closed_tickets_page(
                guild.id, limit, page, member.id if member is not None else None,
            )
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    await interaction.followup.send(
        embed=format_closed_ticket_inventory(
            tickets, page=page, limit=limit, has_more=has_more, member=member,
        ),
        ephemeral=True,
    )


@ticket_group.command(name="stats", description="Show aggregate ticket and ticket-panel counts for this server.")
async def ticket_stats(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        summary = await CommunityWorkflowService(session).ticket_operations_summary(guild.id)
    await interaction.followup.send(
        embed=format_ticket_operations_summary(summary),
        ephemeral=True,
    )


@ticket_group.command(name="open", description="Open a private support ticket.")
async def ticket_open(interaction: discord.Interaction, reason: str = "No details provided"):
    ctx = await _context(interaction)
    if ctx is None: return
    bot, db, guild, actor = ctx
    async with db.session() as session:
        service = CommunityWorkflowService(session)
        settings = await service.ticket_settings(guild.id)
        existing = await session.scalar(select(CommunityTicket).where(CommunityTicket.guild_id == guild.id, CommunityTicket.opener_id == actor.id, CommunityTicket.status == "open"))
    if settings is None or settings.category_id is None or settings.staff_role_id is None:
        await interaction.response.send_message("Tickets are not configured. Ask an administrator to run ticket setup.", ephemeral=True); return
    if existing is not None:
        await interaction.response.send_message(f"You already have an open ticket: <#{existing.channel_id}>.", ephemeral=True); return
    category = guild.get_channel(settings.category_id)
    staff_role = guild.get_role(settings.staff_role_id)
    if not isinstance(category, discord.CategoryChannel) or staff_role is None:
        await interaction.response.send_message("Ticket configuration is invalid. Contact an administrator.", ephemeral=True); return
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        actor: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True),
        staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True),
    }
    if guild.me:
        overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)
    await interaction.response.defer(ephemeral=True)
    channel = None
    try:
        channel = await guild.create_text_channel(
            name=f"ticket-{actor.name[:30]}".lower().replace(" ", "-"),
            category=category, overwrites=overwrites,
            topic=f"Calypsa ticket for user {actor.id}; reason: {reason[:300]}",
            reason=f"Ticket opened by {actor.id}",
        )
        await channel.send(
            f"{actor.mention} {staff_role.mention} — your ticket is open.\n**Reason:** {discord.utils.escape_mentions(reason[:500])}",
            allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False),
        )
        async with db.session() as session:
            item = await CommunityWorkflowService(session).create_ticket(guild.id, channel.id, actor.id)
    except IntegrityError:
        cleanup_error = None
        if channel is not None:
            try:
                await channel.delete(reason="Calypsa ticket creation lost an open-ticket race")
            except discord.HTTPException as exc:
                cleanup_error = exc
                log.exception("Could not remove duplicate ticket channel %s.", channel.id)
        if cleanup_error is not None and channel is not None:
            audit_event = getattr(bot, "_audit_event", None)
            if callable(audit_event):
                try:
                    await audit_event(
                        guild, "ticket_channel_cleanup_failed", actor_id=actor.id,
                        target_id=actor.id, channel_id=channel.id,
                        resource_type="discord_channel", resource_id=channel.id,
                        details={"cleanup_reason": "duplicate_open_race", "error_type": type(cleanup_error).__name__},
                    )
                except Exception:
                    log.exception("Could not audit failed duplicate ticket cleanup for channel %s.", channel.id)
            await interaction.followup.send(
                f"An open ticket already exists, but I could not remove the extra channel (ID: {channel.id}). A staff member must delete it manually.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "You already have an open ticket. Use that ticket or close it before opening another.",
                ephemeral=True,
            )
        return
    except Exception:
        log.exception("Ticket creation failed in guild %s.", guild.id)
        cleanup_error = None
        if channel is not None:
            try:
                await channel.delete(reason="Calypsa ticket creation failed before persistence")
            except discord.HTTPException as cleanup_exc:
                cleanup_error = cleanup_exc
                log.exception("Could not clean up failed ticket channel %s.", channel.id)
        if cleanup_error is not None and channel is not None:
            audit_event = getattr(bot, "_audit_event", None)
            if callable(audit_event):
                try:
                    await audit_event(
                        guild, "ticket_channel_cleanup_failed", actor_id=actor.id,
                        target_id=actor.id, channel_id=channel.id,
                        resource_type="discord_channel", resource_id=channel.id,
                        details={"cleanup_reason": "ticket_creation_failure", "error_type": type(cleanup_error).__name__},
                    )
                except Exception:
                    log.exception("Could not audit failed ticket cleanup for channel %s.", channel.id)
            await interaction.followup.send(
                f"The ticket could not be created and its temporary channel (ID: {channel.id}) could not be removed. A staff member must delete it manually.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "The ticket could not be created. Please try again later.",
                ephemeral=True,
            )
        return
    audit_event = getattr(bot, "_audit_event", None)
    if callable(audit_event):
        try:
            await audit_event(
                guild, "ticket_opened", actor_id=actor.id, target_id=actor.id,
                channel_id=channel.id, resource_type="community_ticket",
                resource_id=item.id,
                details={"ticket_id": item.id, "reason_length": len(reason)},
            )
        except Exception:
            log.exception("Could not audit ticket creation for channel %s.", channel.id)
    await interaction.followup.send(
        f"Your ticket has been created: {channel.mention}.",
        ephemeral=True,
    )

@ticket_group.command(name="finalize", description="Retry deletion of an already-closed ticket channel after explicit confirmation.")
@app_commands.describe(ticket_id="Closed ticket ID; open tickets cannot be finalized")
async def ticket_finalize(
    interaction: discord.Interaction,
    ticket_id: app_commands.Range[int, 1, 2_147_483_647],
):
    await interaction.response.defer(ephemeral=True)
    ctx = await _context(interaction, "community.manage", already_deferred=True)
    if ctx is None:
        return
    bot, db, guild, actor = ctx
    try:
        async with db.session() as session:
            item = await CommunityWorkflowService(session).ticket_for_finalization(guild.id, ticket_id)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    if item is None:
        await interaction.followup.send(
            "No closed ticket with that ID exists in this server. Open tickets cannot be finalized.",
            ephemeral=True,
        )
        return
    channel = await resolve_closed_ticket_channel(guild, item.channel_id)
    if channel is None:
        await interaction.followup.send(
            "The closed ticket channel is missing or is not a text channel. No action was taken.",
            ephemeral=True,
        )
        return
    if guild.me is None or not channel.permissions_for(guild.me).manage_channels:
        await interaction.followup.send(
            "I need Manage Channels in the closed ticket channel before I can offer cleanup.",
            ephemeral=True,
        )
        return
    view = TicketChannelFinalizationView(
        bot=bot, database=db, guild=guild, ticket_id=item.id,
        channel_id=item.channel_id, actor_id=actor.id, opener_id=item.opener_id,
    )
    message = await interaction.followup.send(
        f"Ticket #{item.id} is already closed. Confirm deletion of {channel.mention}. "
        "The transcript and ticket record will be preserved.",
        view=view, ephemeral=True, wait=True,
    )
    view.message = message


@ticket_group.command(name="close", description="Close the current ticket and save its transcript.")
async def ticket_close(interaction: discord.Interaction):
    ctx = await _context(interaction)
    if ctx is None: return
    bot, db, guild, actor = ctx
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("Use this command inside a ticket channel.", ephemeral=True); return
    async with db.session() as session:
        service = CommunityWorkflowService(session)
        item = await service.ticket(interaction.channel.id)
        settings = await service.ticket_settings(guild.id)
    if item is None:
        await interaction.response.send_message("This channel is not an open Calypsa ticket.", ephemeral=True); return
    staff_role = guild.get_role(settings.staff_role_id) if settings and settings.staff_role_id else None
    if actor.id != item.opener_id and (staff_role is None or staff_role not in actor.roles) and actor.id != guild.owner_id:
        await interaction.response.send_message("Only the ticket opener or configured staff can close this ticket.", ephemeral=True); return
    await interaction.response.defer(ephemeral=True)
    messages = [message async for message in interaction.channel.history(limit=200, oldest_first=False)]
    messages.reverse()
    transcript = build_ticket_transcript(messages)
    try:
        async with db.session() as session:
            service = CommunityWorkflowService(session)
            item = await service.ticket(interaction.channel.id)
            if item is None:
                await interaction.followup.send("This ticket has already been closed.", ephemeral=True)
                return
            if settings and settings.transcript_channel_id:
                destination = guild.get_channel(settings.transcript_channel_id)
                if not isinstance(destination, discord.TextChannel):
                    await interaction.followup.send(
                        "The transcript archive channel is unavailable; this ticket remains open.",
                        ephemeral=True,
                    )
                    return
                marker = f"[Calypsa ticket transcript #{item.id}]"
                already_archived = False
                async for archived in destination.history(limit=100):
                    if bot.user is not None and archived.author.id == bot.user.id and marker in archived.content:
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
        log.exception("Ticket transcript archival failed for channel %s.", interaction.channel.id)
        await interaction.followup.send(
            "The transcript could not be archived, so the ticket remains open. Fix archive permissions and retry.",
            ephemeral=True,
        )
        return
    if not closed:
        await interaction.followup.send("This ticket has already been closed.", ephemeral=True)
        return
    audit_event = getattr(bot, "_audit_event", None)
    if callable(audit_event):
        try:
            await audit_event(
                guild, "ticket_closed", actor_id=actor.id, target_id=item.opener_id,
                channel_id=interaction.channel.id, resource_type="community_ticket",
                resource_id=item.id,
                details={"ticket_id": item.id, "transcript_characters": len(transcript)},
            )
        except Exception:
            log.exception("Could not audit ticket closure for channel %s.", interaction.channel.id)
    await interaction.followup.send("Ticket closed. This channel will be removed in 10 seconds.", ephemeral=True)
    try:
        await interaction.channel.delete(delay=10)
    except (discord.Forbidden, discord.HTTPException) as exc:
        log.exception("Closed ticket channel %s could not be deleted.", interaction.channel.id)
        if callable(audit_event):
            try:
                await audit_event(
                    guild, "ticket_channel_delete_failed", actor_id=actor.id,
                    target_id=item.opener_id, channel_id=interaction.channel.id,
                    resource_type="community_ticket", resource_id=item.id,
                    details={"error_type": type(exc).__name__},
                )
            except Exception:
                log.exception("Could not audit ticket channel deletion failure for channel %s.", interaction.channel.id)
        await interaction.followup.send(
            f"The ticket is closed and its transcript is archived, but the channel could not be deleted (ID: {interaction.channel.id}). A staff member must remove it manually.",
            ephemeral=True,
        )

# Server blacklist
blacklist_group = app_commands.Group(name="blacklist", description="Manage the server-level automatic ban blacklist.")


@blacklist_group.command(name="add", description="Add a user to the server blacklist.")
async def blacklist_add(interaction: discord.Interaction, user: discord.User, reason: str):
    ctx = await _context(interaction, "moderation.blacklist.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        await ModerationBlacklistService(session).add(guild.id, user.id, reason, actor.id)
    member = guild.get_member(user.id)
    if member is not None:
        me = guild.me
        if member.id == guild.owner_id or (actor.id != guild.owner_id and actor.top_role <= member.top_role):
            await interaction.response.send_message("Blacklist entry saved, but the current member cannot be banned due to role hierarchy.", ephemeral=True); return
        if me is None or not me.guild_permissions.ban_members or me.top_role <= member.top_role:
            await interaction.response.send_message("Blacklist entry saved, but Calypsa cannot ban this member. The entry will apply if they rejoin.", ephemeral=True); return
        try:
            await guild.ban(member, reason=f"Calypsa blacklist: {reason[:400]}")
        except discord.HTTPException:
            log.exception("Immediate blacklist ban failed for user %s in guild %s.", user.id, guild.id)
            await interaction.response.send_message("Blacklist entry saved, but Discord rejected the immediate ban.", ephemeral=True); return
    await interaction.response.send_message(f"Added {user} ({user.id}) to the server blacklist.", ephemeral=True)


@blacklist_group.command(name="remove", description="Remove a user from the server blacklist.")
async def blacklist_remove(interaction: discord.Interaction, user_id: str):
    ctx = await _context(interaction, "moderation.blacklist.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    try: uid = int(user_id)
    except ValueError:
        await interaction.response.send_message("User ID must be numeric.", ephemeral=True); return
    async with db.session() as session:
        removed = await ModerationBlacklistService(session).remove(guild.id, uid, actor.id)
    await interaction.response.send_message("Blacklist entry removed." if removed else "Blacklist entry not found. Removing an entry does not unban the user.", ephemeral=True)


@blacklist_group.command(name="list", description="List recent server blacklist entries.")
async def blacklist_list(interaction: discord.Interaction):
    ctx = await _context(interaction, "moderation.blacklist.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session:
        entries = await ModerationBlacklistService(session).list(guild.id, 20)
    if not entries:
        await interaction.response.send_message("The server blacklist is empty.", ephemeral=True); return
    await interaction.response.send_message("\n".join(f"**{x.user_id}** — {discord.utils.escape_markdown(x.reason[:120])}" for x in entries), ephemeral=True)



# Configurable role-based moderation mute
mute_role_group = app_commands.Group(name="mute-role", description="Configure and apply timed role-based moderation mutes.")


@mute_role_group.command(name="setup", description="Choose the server's timed mute role.")
async def mute_role_setup(interaction: discord.Interaction, role: discord.Role):
    ctx = await _context(interaction, "moderation.mute_role.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            await ModerationService(session).configure_mute_role(guild, actor, role)
        await interaction.response.send_message(f"Configured {role.mention} as the timed mute role. Ensure channel overwrites deny Send Messages, Send Messages in Threads, Add Reactions and Speak.", ephemeral=True)
    except ModerationError as exc:
        await interaction.response.send_message(f"Mute-role setup denied: {exc}", ephemeral=True)


@mute_role_group.command(name="apply", description="Apply the configured mute role for a bounded duration.")
@app_commands.describe(member="Member to mute", minutes="Duration (1–43,200 minutes)", reason="Moderation reason")
async def mute_role_apply(interaction: discord.Interaction, member: discord.Member, minutes: app_commands.Range[int, 1, 43200], reason: str):
    ctx = await _context(interaction, "moderation.mute_role.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    try:
        async with db.session() as session:
            case = await ModerationService(session).apply_role_mute(guild, actor, member, timedelta(minutes=minutes), reason)
        await interaction.followup.send(f"Applied the configured mute role to {member.mention} for {minutes} minute(s). Case **#{case.case_number}**.", ephemeral=True)
    except ModerationError as exc:
        await interaction.followup.send(f"Role mute denied: {exc}", ephemeral=True)


@mute_role_group.command(name="remove", description="Remove the configured mute role from a member.")
@app_commands.describe(member="Member to unmute", reason="Reason for removing the mute role")
async def mute_role_remove(interaction: discord.Interaction, member: discord.Member, reason: str = "Manual role unmute"):
    ctx = await _context(interaction, "moderation.mute_role.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    try:
        async with db.session() as session:
            case = await ModerationService(session).remove_role_mute(guild, actor, member, reason)
        await interaction.followup.send(f"Removed the configured mute role from {member.mention}. Case **#{case.case_number}**.", ephemeral=True)
    except ModerationError as exc:
        await interaction.followup.send(f"Role unmute denied: {exc}", ephemeral=True)


# Advanced moderation: warning escalation and private case notes
warnings_group = app_commands.Group(name="warnings", description="Configure automatic escalation for repeated warnings.")


@warnings_group.command(name="status", description="Show the server warning escalation policy.")
async def warnings_status(interaction: discord.Interaction):
    ctx = await _context(interaction, "moderation.warning_policy.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session:
        policy = await ModerationService(session).get_warning_policy(guild.id)
    if policy is None:
        await interaction.response.send_message("Warning escalation is not configured and is disabled.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"Warning escalation: **{'Enabled' if policy.enabled else 'Disabled'}** · "
        f"threshold **{policy.threshold}** · window **{policy.window_seconds // 86400} day(s)** · "
        f"timeout **{policy.timeout_seconds // 60} minute(s)**.",
        ephemeral=True,
    )


@warnings_group.command(name="configure", description="Enable warning escalation for repeated warnings.")
@app_commands.describe(
    threshold="Completed warnings required (2–10)",
    timeout_minutes="Automatic timeout duration in minutes (1–40,320)",
    window_days="Rolling warning window in days (1–90)",
)
async def warnings_configure(
    interaction: discord.Interaction,
    threshold: app_commands.Range[int, 2, 10],
    timeout_minutes: app_commands.Range[int, 1, 40320],
    window_days: app_commands.Range[int, 1, 90] = 30,
):
    ctx = await _context(interaction, "moderation.warning_policy.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        policy = await ModerationService(session).configure_warning_policy(
            guild.id, actor.id, enabled=True, threshold=threshold,
            timeout_minutes=timeout_minutes, window_days=window_days,
        )
    await interaction.response.send_message(
        f"Warning escalation enabled: **{policy.threshold} warnings** within "
        f"**{policy.window_seconds // 86400} day(s)** triggers a "
        f"**{policy.timeout_seconds // 60}-minute timeout**.",
        ephemeral=True,
    )


@warnings_group.command(name="disable", description="Disable automatic warning escalation.")
async def warnings_disable(interaction: discord.Interaction):
    ctx = await _context(interaction, "moderation.warning_policy.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        service = ModerationService(session)
        current = await service.get_warning_policy(guild.id)
        if current is None:
            await interaction.response.send_message("Warning escalation is already disabled.", ephemeral=True)
            return
        await service.configure_warning_policy(
            guild.id, actor.id, enabled=False, threshold=current.threshold,
            timeout_minutes=max(1, current.timeout_seconds // 60),
            window_days=max(1, current.window_seconds // 86400),
        )
    await interaction.response.send_message("Warning escalation disabled. Existing warning cases were retained.", ephemeral=True)


@app_commands.command(name="case-note", description="Add a private staff note to a moderation case.")
@app_commands.guild_only()
@app_commands.describe(case_number="Moderation case number", note="Private staff note (1–1,000 characters)")
async def case_note_command(interaction: discord.Interaction, case_number: int, note: str):
    ctx = await _context(interaction, "moderation.case.note")
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            item = await ModerationService(session).add_case_note(guild.id, case_number, actor.id, note)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    await interaction.response.send_message(
        f"Added staff note **#{item.id}** to moderation case **#{case_number}**.",
        ephemeral=True,
    )


@app_commands.command(name="case-notes", description="View private staff notes attached to a moderation case.")
@app_commands.guild_only()
@app_commands.describe(case_number="Moderation case number")
async def case_notes_command(interaction: discord.Interaction, case_number: int):
    ctx = await _context(interaction, "moderation.case.view")
    if ctx is None: return
    _, db, guild, _ = ctx
    try:
        async with db.session() as session:
            notes = await ModerationService(session).get_case_notes(guild.id, case_number)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    if not notes:
        await interaction.response.send_message(f"No staff notes are attached to case **#{case_number}**.", ephemeral=True)
        return
    lines = [
        f"**Note #{item.id}** · <@{item.author_user_id}> · {discord.utils.format_dt(item.created_at, style='R')}\n"
        f"{discord.utils.escape_mentions(item.note)}"
        for item in notes[-15:]
    ]
    await interaction.response.send_message(f"**Staff notes for case #{case_number}**\n" + "\n".join(lines), ephemeral=True)



# Scheduled automation
schedule_group = app_commands.Group(
    name="schedule",
    description="Create, inspect and cancel scheduled server announcements.",
)


@schedule_group.command(name="create", description="Schedule a message in a server text channel.")
@app_commands.describe(
    channel="Text channel that will receive the message",
    run_at="ISO-8601 timestamp with timezone, e.g. 2026-12-21T18:30:00+07:00",
    message="Message content (1–2,000 characters)",
)
async def schedule_create(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    run_at: str,
    message: str,
):
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    if channel.guild.id != guild.id:
        await interaction.response.send_message("Choose a text channel from this server.", ephemeral=True)
        return
    if not message.strip() or len(message) > 2000:
        await interaction.response.send_message("Message content must contain 1–2,000 characters.", ephemeral=True)
        return
    try:
        scheduled_at = parse_schedule_time(run_at)
        async with db.session() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            permissions = RBACService(session)
            direct = (await permissions.check(subject, "automation.schedule")).allowed
            request = (await permissions.check(subject, "automation.schedule.request")).allowed
            if not direct and not request:
                await interaction.response.send_message(
                    "Missing Calypsa permission: automation.schedule.request.", ephemeral=True
                )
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
        await interaction.response.send_message(f"Could not schedule message: {exc}", ephemeral=True)
        return
    if job.status == "pending_approval":
        response = f"Schedule request **#{job.id}** was submitted for staff approval. It will not be sent until approved."
    else:
        response = (
            f"Scheduled message **#{job.id}** for {channel.mention} at "
            f"{discord.utils.format_dt(scheduled_at, style='F')} "
            f"({discord.utils.format_dt(scheduled_at, style='R')})."
        )
    await interaction.response.send_message(response, ephemeral=True)


@schedule_group.command(name="list", description="List your scheduled jobs or all jobs if you can manage automation.")
async def schedule_list(interaction: discord.Interaction):
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    async with db.session() as session:
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        permissions = RBACService(session)
        can_manage = (await permissions.check(subject, "automation.manage")).allowed
        can_schedule = (await permissions.check(subject, "automation.schedule")).allowed
        can_request = (await permissions.check(subject, "automation.schedule.request")).allowed
        if not can_manage and not can_schedule and not can_request:
            await interaction.response.send_message(
                "Missing Calypsa permission: automation.schedule.", ephemeral=True
            )
            return
        jobs = await SchedulerService(session).list_jobs(
            guild_id=guild.id,
            created_by=None if can_manage else actor.id,
            limit=20,
        )
    if not jobs:
        await interaction.response.send_message("No scheduled jobs were found.", ephemeral=True)
        return
    lines = [
        f"**#{job.id}** · {job.job_type} · **{job.status}** · "
        f"{discord.utils.format_dt(job.run_at, style='R')} · Channel ID {job.payload.get('channel_id', 'N/A')}"
        + (" · DELIVERY OUTCOME UNKNOWN — inspect the channel before manually retrying." if job.status == "delivery_unknown" else "")
        + (f" · Delivered message ID {job.delivered_message_id}" if job.delivered_message_id else "")
        for job in jobs
    ]
    await interaction.response.send_message("**Scheduled jobs**\n" + "\n".join(lines), ephemeral=True)


@schedule_group.command(name="cancel", description="Cancel a pending scheduled job.")
@app_commands.describe(job_id="Scheduled job ID")
async def schedule_cancel(
    interaction: discord.Interaction,
    job_id: app_commands.Range[int, 1, 2147483647],
):
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    async with db.session() as session:
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        permissions = RBACService(session)
        can_manage = (await permissions.check(subject, "automation.manage")).allowed
        can_schedule = (await permissions.check(subject, "automation.schedule")).allowed
        can_request = (await permissions.check(subject, "automation.schedule.request")).allowed
        if not can_manage and not can_schedule and not can_request:
            await interaction.response.send_message(
                "Missing Calypsa permission: automation.schedule.request.", ephemeral=True
            )
            return
        cancelled = await SchedulerService(session).cancel(
            guild_id=guild.id,
            job_id=job_id,
            actor_id=actor.id,
            allow_manage=can_manage,
        )
        await session.commit()
    if cancelled:
        await interaction.response.send_message(f"Scheduled job **#{job_id}** was cancelled.", ephemeral=True)
    else:
        await interaction.response.send_message(
            "The job was not found, is no longer pending, or you do not own it.",
            ephemeral=True,
        )


@schedule_group.command(name="retry", description="Manually re-queue a failed job after confirming it is safe.")
@app_commands.describe(
    job_id="Failed scheduled job ID",
    confirmation="Type I_CONFIRM_SAFE_RETRY after reviewing the failure",
    note="Optional operator note (500 characters maximum)",
)
async def schedule_retry(
    interaction: discord.Interaction,
    job_id: app_commands.Range[int, 1, 2147483647],
    confirmation: str,
    note: str = "",
):
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            if not (await RBACService(session).check(subject, "automation.manage")).allowed:
                await interaction.response.send_message("Missing Calypsa permission: automation.manage.", ephemeral=True)
                return
            changed = await SchedulerService(session).retry_failed(
                guild_id=guild.id, job_id=job_id, actor_id=actor.id,
                confirmation=confirmation, note=note,
            )
            await session.commit()
    except SchedulerError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    if changed:
        await interaction.response.send_message(f"Failed scheduled job **#{job_id}** was manually re-queued.", ephemeral=True)
    else:
        await interaction.response.send_message("The job is not a retryable failed job in this server.", ephemeral=True)


@schedule_group.command(name="health", description="Show aggregate scheduler health for this server.")
async def schedule_health(interaction: discord.Interaction):
    ctx = await _context(interaction, "automation.manage")
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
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
    await interaction.response.send_message("**Automation health**\n" + "\n".join(lines), ephemeral=True)


@schedule_group.command(name="inspect", description="Inspect a scheduled job and its delivery state.")
@app_commands.describe(job_id="Scheduled job ID")
async def schedule_inspect(interaction: discord.Interaction, job_id: app_commands.Range[int, 1, 2147483647]):
    ctx = await _context(interaction, "automation.manage")
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        job = await SchedulerService(session).get_job(guild_id=guild.id, job_id=job_id)
    if job is None:
        await interaction.response.send_message("That scheduled job was not found in this server.", ephemeral=True)
        return
    lines = [
        f"**Scheduled job #{job.id}**",
        f"Status: {job.status}",
        f"Type: {job.job_type}",
        f"Destination channel ID: {job.payload.get('channel_id', 'N/A')}",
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
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@schedule_group.command(name="resolve", description="Privileged manual resolution of an unknown delivery.")
@app_commands.describe(
    job_id="Unresolved scheduled job ID",
    action="Mark as sent or manually retry",
    confirmation="I_VERIFIED_DELIVERY or I_ACCEPT_DUPLICATE_RISK",
    note="Optional operator note (500 characters maximum)",
)
@app_commands.choices(action=[
    app_commands.Choice(name="Mark as sent", value="sent"),
    app_commands.Choice(name="Retry (duplicate risk)", value="retry"),
])
async def schedule_resolve(
    interaction: discord.Interaction,
    job_id: app_commands.Range[int, 1, 2147483647],
    action: app_commands.Choice[str],
    confirmation: str,
    note: str = "",
):
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            if not (await RBACService(session).check(subject, "automation.manage")).allowed:
                await interaction.response.send_message("Missing Calypsa permission: automation.manage.", ephemeral=True)
                return
            changed = await SchedulerService(session).resolve_delivery_unknown(
                guild_id=guild.id, job_id=job_id, actor_id=actor.id,
                action=action.value, confirmation=confirmation, note=note,
            )
            await session.commit()
    except SchedulerError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    if changed:
        result = "marked as delivered" if action.value == "sent" else "queued for a manual retry"
        await interaction.response.send_message(f"Scheduled job **#{job_id}** was {result}.", ephemeral=True)
    else:
        await interaction.response.send_message(
            "The job is not an unresolved delivery in this server, or it was already resolved.",
            ephemeral=True,
        )


@schedule_group.command(name="requests", description="List schedule requests awaiting staff approval.")
async def schedule_requests(interaction: discord.Interaction):
    ctx = await _context(interaction, "automation.schedule.approve")
    if ctx is None:
        return
    _, db, guild, _ = ctx
    async with db.session() as session:
        jobs = await SchedulerService(session).list_pending_approvals(guild_id=guild.id)
    if not jobs:
        await interaction.response.send_message("There are no schedule requests awaiting approval.", ephemeral=True)
        return
    lines = [f"**#{job.id}** · requested by <@{job.created_by}> · {discord.utils.format_dt(job.run_at, style='R')} · Channel ID {job.payload.get('channel_id', 'N/A')}" for job in jobs]
    await interaction.response.send_message("**Pending schedule requests**" + "\n" + "\n".join(lines), ephemeral=True)


async def _review_schedule_slash(interaction: discord.Interaction, job_id: int, *, approve: bool, note: str = ""):
    ctx = await _context(interaction)
    if ctx is None:
        return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            if not (await RBACService(session).check(subject, "automation.schedule.approve")).allowed:
                await interaction.response.send_message("Missing Calypsa permission: automation.schedule.approve.", ephemeral=True)
                return
            changed = await SchedulerService(session).review_request(
                guild_id=guild.id, job_id=job_id, actor_id=actor.id,
                approve=approve, note=note,
            )
            await session.commit()
    except SchedulerError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    if changed:
        action = "approved and queued" if approve else "rejected"
        await interaction.response.send_message(f"Schedule request **#{job_id}** was {action}.", ephemeral=True)
    else:
        await interaction.response.send_message("The request was not found, is no longer pending, or cannot be approved by its requester.", ephemeral=True)


@schedule_group.command(name="approve", description="Approve a pending scheduled message request.")
@app_commands.describe(job_id="Pending schedule request ID", note="Optional review note")
async def schedule_approve(interaction: discord.Interaction, job_id: app_commands.Range[int, 1, 2147483647], note: str = ""):
    await _review_schedule_slash(interaction, job_id, approve=True, note=note)


@schedule_group.command(name="reject", description="Reject a pending scheduled message request.")
@app_commands.describe(job_id="Pending schedule request ID", note="Optional review note")
async def schedule_reject(interaction: discord.Interaction, job_id: app_commands.Range[int, 1, 2147483647], note: str = ""):
    await _review_schedule_slash(interaction, job_id, approve=False, note=note)


# Backup & recovery — restore is withheld until guarded dry-run and confirmation are implemented.
backup_group = app_commands.Group(name="backup", description="Create and verify server configuration backups.")

@backup_group.command(name="create", description="Create an immutable configuration snapshot for this server.")
async def backup_create(interaction: discord.Interaction):
    from calypsa.backups import BackupService
    ctx = await _context(interaction, "backup.manage")
    if ctx is None: return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    async with db.session() as session:
        item = await BackupService(session).create(guild.id, actor.id)
        await session.commit()
    await interaction.followup.send(f"Configuration backup created: `{item.backup_id}` · schema v{item.schema_version} · SHA-256 `{item.checksum[:16]}…`.", ephemeral=True)

@backup_group.command(name="list", description="List the latest configuration backups for this server.")
async def backup_list(interaction: discord.Interaction):
    from calypsa.backups import BackupService
    ctx = await _context(interaction, "backup.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    await interaction.response.defer(ephemeral=True)
    async with db.session() as session:
        items = await BackupService(session).list(guild.id, 10)
    if not items:
        await interaction.followup.send("No configuration backups exist for this server.", ephemeral=True)
        return
    lines = [f"`{item.backup_id}` · {discord.utils.format_dt(item.created_at, style='R')} · schema v{item.schema_version}" for item in items]
    await interaction.followup.send("**Recent configuration backups**\n" + "\n".join(lines), ephemeral=True)

@backup_group.command(name="verify", description="Verify a backup's schema, guild binding and SHA-256 checksum.")
@app_commands.describe(backup_id="Backup ID returned by /backup create")
async def backup_verify(interaction: discord.Interaction, backup_id: str):
    from calypsa.backups import BackupError, BackupService
    ctx = await _context(interaction, "backup.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    await interaction.response.defer(ephemeral=True)
    async with db.session() as session:
        try:
            item, valid, message = await BackupService(session).verify(guild.id, backup_id)
        except BackupError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
    await interaction.followup.send(f"Backup `{item.backup_id}`: **{'VALID' if valid else 'INVALID'}** — {message}", ephemeral=True)



@backup_group.command(name="preview", description="Preview backup changes without modifying server configuration.")
@app_commands.describe(backup_id="Backup ID returned by /backup create")
async def backup_preview(interaction: discord.Interaction, backup_id: str):
    from calypsa.backups import BackupError, BackupService
    ctx = await _context(interaction, "backup.manage")
    if ctx is None: return
    _, db, guild, _ = ctx
    await interaction.response.defer(ephemeral=True)
    async with db.session() as session:
        try:
            item, summary = await BackupService(session).preview(guild.id, backup_id)
        except BackupError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
    lines = [
        f"`{table}`: {counts['would_add']} new · {counts['unchanged']} unchanged · {counts['conflict']} conflicts"
        for table, counts in summary.items() if any(counts.values())
    ]
    body = "\n".join(lines) or "No configuration rows are present in this snapshot."
    if len(body) > 1700:
        body = body[:1650] + "\n…Additional tables omitted from this preview."
    await interaction.followup.send(
        f"**Read-only restore preview** for `{item.backup_id}`\n"
        "No data was changed. Existing records with different values are conflicts and will not be overwritten.\n" + body,
        ephemeral=True,
    )


@backup_group.command(name="restore-request", description="Create a private, short-lived authorization for additive restore.")
@app_commands.describe(backup_id="Backup ID to restore")
async def backup_restore_request(interaction: discord.Interaction, backup_id: str):
    from calypsa.backups import BackupError, BackupService
    ctx = await _context(interaction, "backup.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    try:
        async with db.sessions.begin() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            if not (await RBACService(session).check(subject, "backup.manage")).allowed:
                raise BackupError("Missing Calypsa permission: backup.manage.")
            request, token = await BackupService(session).create_restore_request(
                guild.id, actor.id, backup_id
            )
        await interaction.followup.send(
            "**Restore authorization created**\n"
            f"Request ID: `{request.request_id}`\n"
            f"Confirmation token: `{token}`\n"
            "This token is shown only to you, expires in 5 minutes, and can be used once. "
            "Run `/backup restore-confirm` with both values. The restore is additive only; "
            "it will not overwrite or delete existing records.",
            ephemeral=True,
        )
    except BackupError as exc:
        await interaction.followup.send(f"Restore request rejected: {exc}", ephemeral=True)


@backup_group.command(name="restore-confirm", description="Confirm and execute an authorized additive restore.")
@app_commands.describe(request_id="Request ID from restore-request", token="Private one-time confirmation token")
async def backup_restore_confirm(interaction: discord.Interaction, request_id: str, token: str):
    from calypsa.backups import BackupError, BackupService
    ctx = await _context(interaction, "backup.manage")
    if ctx is None:
        return
    _, db, guild, actor = ctx
    await interaction.response.defer(ephemeral=True)
    try:
        async with db.sessions.begin() as session:
            subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
            if not (await RBACService(session).check(subject, "backup.manage")).allowed:
                raise BackupError("Missing Calypsa permission: backup.manage.")
            result = await BackupService(session).restore_additive(
                guild.id, actor.id, request_id, token
            )
        await interaction.followup.send(
            f"**Additive restore completed.** Added: {result['added']} · "
            f"Unchanged: {result['unchanged']} · Conflicts: {result['conflicts']}. "
            "No existing records were overwritten or deleted.",
            ephemeral=True,
        )
    except BackupError as exc:
        await interaction.followup.send(f"Restore stopped: {exc}", ephemeral=True)
    except Exception:
        log.exception("Unexpected additive backup restore failure in guild %s", guild.id)
        await interaction.followup.send(
            "Restore failed unexpectedly. The database transaction was rolled back; no partial restore was committed.",
            ephemeral=True,
        )


# Community social tooling slash parity
counter_group = app_commands.Group(name="counter", description="Manage live server-stat channel counters.")
custom_commands_group = app_commands.Group(name="cc", description="Manage safe custom commands and autoresponders.")
starboard_group = app_commands.Group(name="starboard", description="Configure the server starboard.")
sticky_group = app_commands.Group(name="sticky", description="Manage persistent channel sticky messages.")

async def _social_context(interaction: discord.Interaction):
    return await _context(interaction, "community.manage")

@counter_group.command(name="list", description="List live channel counters.")
async def counter_list(interaction: discord.Interaction):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: rows = await CommunityService(session).list_counters(guild.id)
    body = "\n".join(f"#{row.id} <#{row.channel_id}> · {row.metric} · {row.label_format}" for row in rows)
    await interaction.response.send_message(body or "No counters configured.", ephemeral=True)

@counter_group.command(name="add", description="Create or update a channel counter.")
async def counter_add(interaction: discord.Interaction, channel: discord.abc.GuildChannel, metric: str, label: str):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session: row = await CommunityService(session).upsert_counter(guild.id, actor.id, channel.id, metric, label)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True); return
    await interaction.response.send_message(f"Counter #{row.id} configured for {channel.mention}.", ephemeral=True)

@counter_group.command(name="remove", description="Remove a channel counter.")
async def counter_remove(interaction: discord.Interaction, counter_id: app_commands.Range[int, 1, 2147483647]):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: removed = await CommunityService(session).remove_counter(guild.id, counter_id)
    await interaction.response.send_message("Counter removed." if removed else "Counter not found.", ephemeral=True)

@custom_commands_group.command(name="list", description="List custom commands.")
async def custom_commands_list(interaction: discord.Interaction):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: rows = await CommunityService(session).list_custom_commands(guild.id)
    body = "\n".join(f"{row.trigger} · {row.cooldown_seconds}s · {row.response[:120]}" for row in rows)
    await interaction.response.send_message(body or "No custom commands configured.", ephemeral=True)

@custom_commands_group.command(name="add", description="Create a literal-only custom command.")
async def custom_commands_add(interaction: discord.Interaction, trigger: str, response: str, cooldown_seconds: app_commands.Range[int, 0, 86400] = 0):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session: row = await CommunityService(session).upsert_custom_command(guild.id, actor.id, trigger, response, cooldown_seconds)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True); return
    await interaction.response.send_message("Custom command " + row.trigger + " saved.", ephemeral=True)

@custom_commands_group.command(name="remove", description="Remove a custom command.")
async def custom_commands_remove(interaction: discord.Interaction, trigger: str):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: removed = await CommunityService(session).remove_custom_command(guild.id, trigger)
    await interaction.response.send_message("Custom command removed." if removed else "Custom command not found.", ephemeral=True)

@starboard_group.command(name="status", description="Show starboard configuration.")
async def starboard_status(interaction: discord.Interaction):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: row = await CommunityService(session).get_starboard_settings(guild.id)
    if row is None: await interaction.response.send_message("Starboard is not configured.", ephemeral=True); return
    await interaction.response.send_message(f"Enabled: {row.enabled} · <#{row.channel_id}> · threshold {row.threshold} · {row.emoji}", ephemeral=True)

@starboard_group.command(name="set", description="Enable or update the starboard.")
async def starboard_set(interaction: discord.Interaction, channel: discord.TextChannel, threshold: app_commands.Range[int, 1, 100] = 3, emoji: str = "⭐"):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session: row = await CommunityService(session).configure_starboard(guild.id, actor.id, enabled=True, channel_id=channel.id, emoji=emoji, threshold=threshold)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True); return
    await interaction.response.send_message(f"Starboard enabled in {channel.mention} at {row.threshold} {row.emoji}.", ephemeral=True)

@starboard_group.command(name="disable", description="Disable the starboard.")
async def starboard_disable(interaction: discord.Interaction):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, actor = ctx
    async with db.session() as session:
        current = await CommunityService(session).get_starboard_settings(guild.id)
        if current is not None: await CommunityService(session).configure_starboard(guild.id, actor.id, enabled=False, channel_id=current.channel_id, emoji=current.emoji, threshold=current.threshold)
    await interaction.response.send_message("Starboard disabled.", ephemeral=True)

@sticky_group.command(name="list", description="List sticky messages.")
async def sticky_list(interaction: discord.Interaction):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: rows = await CommunityService(session).list_sticky(guild.id)
    body = "\n".join(f"<#{row.channel_id}> · {row.content[:120]}" for row in rows)
    await interaction.response.send_message(body or "No sticky messages configured.", ephemeral=True)

@sticky_group.command(name="set", description="Set a channel sticky message.")
async def sticky_set(interaction: discord.Interaction, channel: discord.TextChannel, content: str):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, actor = ctx
    try:
        async with db.session() as session: await CommunityService(session).configure_sticky(guild.id, actor.id, channel.id, content)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True); return
    await interaction.response.send_message(f"Sticky message configured for {channel.mention}.", ephemeral=True)

@sticky_group.command(name="remove", description="Remove a channel sticky message.")
async def sticky_remove(interaction: discord.Interaction, channel: discord.TextChannel):
    ctx = await _social_context(interaction)
    if ctx is None: return
    _, db, guild, _ = ctx
    async with db.session() as session: removed = await CommunityService(session).remove_sticky(guild.id, channel.id)
    await interaction.response.send_message("Sticky message removed." if removed else "Sticky message not found.", ephemeral=True)


# Read-only server information commands
@app_commands.command(name="serverinfo", description="Show server ownership, membership, channels and settings.")
@app_commands.guild_only()
async def server_info_command(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    await interaction.response.send_message(embed=server_info_embed(guild))


@app_commands.command(name="userinfo", description="Show public account and server-membership information for a member.")
@app_commands.guild_only()
async def user_info_command(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    target = member or interaction.user
    if not isinstance(target, discord.Member) or target.guild.id != guild.id:
        await interaction.response.send_message("Choose a member from this server.", ephemeral=True)
        return
    await interaction.response.send_message(embed=user_info_embed(target))


@app_commands.command(name="roleinfo", description="Show details and enabled permissions for a server role.")
@app_commands.guild_only()
async def role_info_command(interaction: discord.Interaction, role: discord.Role) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    if role.guild.id != guild.id:
        await interaction.response.send_message("Choose a role from this server.", ephemeral=True)
        return
    await interaction.response.send_message(embed=role_info_embed(role))


@app_commands.command(name="channelinfo", description="Show details for a text, voice, stage, forum or category channel.")
@app_commands.guild_only()
async def channel_info_command(interaction: discord.Interaction, channel: discord.abc.GuildChannel) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    if channel.guild.id != guild.id:
        await interaction.response.send_message("Choose a channel from this server.", ephemeral=True)
        return
    await interaction.response.send_message(embed=channel_info_embed(channel))


@app_commands.command(name="membercount", description="Show the current server member total.")
@app_commands.guild_only()
async def member_count_command(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
        return
    await interaction.response.send_message(embed=member_count_embed(guild))


def register_parity_commands(tree: app_commands.CommandTree) -> None:
    """Register slash counterparts for all prefix-only feature families."""
    for group in (quarantine_group, security_group, roles_group, community_group, giveaway_group, ticket_group, blacklist_group, warnings_group, mute_role_group, schedule_group, backup_group, counter_group, custom_commands_group, starboard_group, sticky_group):
        tree.add_command(group)
    for command in (
        invite_stats_command, invite_leaderboard_command, suggest_command, report_command,
        report_resolve_command, poll_command, poll_results_command, poll_close_command, afk_command, case_note_command, case_notes_command,
        server_info_command, user_info_command, role_info_command, channel_info_command,
        member_count_command,
    ):
        tree.add_command(command)
