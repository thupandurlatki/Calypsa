"""Persistent, database-bound Discord ticket-opening panels."""
from __future__ import annotations

import asyncio
import logging
import re

import discord
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import CommunityTicket

log = logging.getLogger(__name__)
CUSTOM_ID_PREFIX = "calypsa_ticket_open:"


def parse_ticket_panel_custom_id(custom_id: object) -> int | None:
    """Return None for unrelated components, zero for malformed ticket IDs."""
    if not isinstance(custom_id, str) or not custom_id.startswith(CUSTOM_ID_PREFIX):
        return None
    raw = custom_id[len(CUSTOM_ID_PREFIX):]
    if not raw.isascii() or not raw.isdecimal():
        return 0
    try:
        panel_id = int(raw)
    except ValueError:
        return 0
    return panel_id if 1 <= panel_id <= 2_147_483_647 else 0


def build_ticket_panel_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Need help? Open a support ticket",
        description="Press the button below to create a private support channel. "
                    "It is visible to you, configured support staff and Calypsa. "
                    "Server administrators may also access it through Discord's Administrator permission.",
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="Powered by Calypsa")
    return embed


def build_ticket_panel_view(panel_id: int, *, disabled: bool = False) -> discord.ui.View:
    if type(panel_id) is not int or not 1 <= panel_id <= 2_147_483_647:
        raise ValueError("Ticket panel ID must be a positive integer.")
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(
        style=discord.ButtonStyle.primary, label="Open a ticket", emoji="🎫",
        custom_id=f"{CUSTOM_ID_PREFIX}{panel_id}", disabled=disabled,
    ))
    return view


async def publish_ticket_panel(database, guild: discord.Guild, actor: discord.Member,
                               channel: discord.TextChannel):
    """Post an inert placeholder, persist its binding, then activate the button."""
    if channel.guild.id != guild.id:
        raise ValueError("Choose a text channel from this server.")
    async with database.session() as session:
        settings = await CommunityWorkflowService(session).ticket_settings(guild.id)
    if settings is None or settings.category_id is None or settings.staff_role_id is None:
        raise ValueError("Tickets are not configured. Run ticket setup before publishing a panel.")
    category = guild.get_channel(settings.category_id)
    staff_role = guild.get_role(settings.staff_role_id)
    if not isinstance(category, discord.CategoryChannel):
        raise ValueError("The configured ticket category is unavailable. Run ticket setup again.")
    if staff_role is None or staff_role.is_default() or staff_role.managed:
        raise ValueError("The configured ticket staff role is unavailable or invalid. Run ticket setup again.")
    bot_member = guild.me
    if bot_member is None or not bot_member.guild_permissions.manage_channels:
        raise ValueError("Calypsa needs Manage Channels to create private ticket channels.")
    try:
        message = await channel.send(
            embed=build_ticket_panel_embed(),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden as exc:
        raise ValueError(
            "Calypsa needs View Channel, Send Messages and Embed Links in the panel channel."
        ) from exc
    except discord.HTTPException as exc:
        log.exception("Discord could not publish a ticket panel in channel %s.", channel.id)
        raise ValueError("Discord could not publish the ticket panel. Check channel permissions and try again.") from exc
    try:
        async with database.session() as session:
            panel = await CommunityWorkflowService(session).create_ticket_panel(
                guild.id, channel.id, message.id, actor.id,
            )
        await message.edit(view=build_ticket_panel_view(panel.id))
        async with database.session() as session:
            activated = await CommunityWorkflowService(session).activate_ticket_panel(panel.id, guild.id)
        if not activated:
            try:
                await message.edit(view=None)
            except discord.HTTPException:
                log.exception("Could not leave inactive ticket panel %s without components.", panel.id)
            return message, None, "The panel was posted but could not be activated. It was left inert."
        return message, panel.id, None
    except Exception:
        log.exception("Ticket panel publication failed in guild %s; its placeholder was retained.", guild.id)
        try:
            await message.edit(view=None)
        except discord.HTTPException:
            log.exception("Could not remove components from failed ticket panel message %s.", message.id)
        return message, None, "The panel was posted but could not be activated. It was left inert."


async def _verify_ticket_persistence(database, channel_id: int):
    """Return (verified, ticket); never treat a failed read as proof of no commit."""
    try:
        async with database.session() as session:
            item = await session.scalar(select(CommunityTicket).where(
                CommunityTicket.channel_id == channel_id,
            ))
        return True, item
    except Exception:
        log.exception("Could not verify ticket persistence for newly-created channel %s.", channel_id)
        return False, None


async def _cleanup_created_channel(bot, guild: discord.Guild, actor: discord.Member,
                                   channel: discord.TextChannel, reason: str) -> bool:
    try:
        await channel.delete(reason=reason)
        return True
    except discord.HTTPException as exc:
        log.exception("Could not clean up unpersisted ticket channel %s.", channel.id)
        audit_event = getattr(bot, "_audit_event", None)
        if callable(audit_event):
            try:
                await audit_event(
                    guild, "ticket_channel_cleanup_failed", actor_id=actor.id,
                    target_id=actor.id, channel_id=channel.id,
                    resource_type="discord_channel", resource_id=channel.id,
                    details={"cleanup_reason": "ticket_panel_creation", "error_type": type(exc).__name__},
                )
            except Exception:
                log.exception("Could not audit failed ticket-panel channel cleanup %s.", channel.id)
        return False


def format_ticket_panel_inventory(
    panels, *, page: int = 1, limit: int = 10, has_more: bool = False,
    status: str = "all",
) -> str:
    titles = {
        "all": "Ticket panels",
        "active": "Active ticket panels",
        "inactive": "Inactive ticket panels",
    }
    if type(status) is not str or status not in titles:
        raise ValueError("Ticket panel status must be one of: all, active, inactive.")
    title = titles[status]
    if not panels:
        lines = [
            f"No {title.lower()} are registered in this server."
            if page == 1 else f"No {title.lower()} are registered on page {page} in this server."
        ]
    else:
        lines = [f"**{title}**" if page == 1 else f"**{title} · Page {page}**"]
        for panel in panels:
            created_at = panel.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=discord.utils.utcnow().tzinfo)
            panel_status = "Active" if panel.is_active else "Inactive"
            lines.append(
                f"#{panel.id} · <#{panel.channel_id}> · {panel_status} · "
                f"{discord.utils.format_dt(created_at, style='R')}"
            )

    prefix_status_arg = f" {status}" if status != "all" else ""
    slash_status_arg = f" status:{status}" if status != "all" else ""
    navigation = []
    if page > 1:
        navigation.append(
            f"Previous: `;ticket panels {limit} {page - 1}{prefix_status_arg}` / "
            f"`/ticket panels limit:{limit} page:{page - 1}{slash_status_arg}`"
        )
    if has_more and panels and page < 1000:
        navigation.append(
            f"Next: `;ticket panels {limit} {page + 1}{prefix_status_arg}` / "
            f"`/ticket panels limit:{limit} page:{page + 1}{slash_status_arg}`"
        )
    elif has_more and panels:
        navigation.append(f"More {title.lower()} exist, but the maximum page (1,000) has been reached.")
    if navigation:
        lines.append("")
        lines.extend(navigation)
    return "\n".join(lines)


async def deactivate_ticket_panel(database, guild: discord.Guild, panel_id: int):
    """Persist deactivation first, then best-effort disable the retained message button."""
    async with database.session() as session:
        panel, was_active = await CommunityWorkflowService(session).deactivate_ticket_panel(
            panel_id, guild.id,
        )
        if panel is None:
            return None, False, False
        panel_id, channel_id, message_id = panel.id, panel.channel_id, panel.message_id
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        try:
            channel = await guild.fetch_channel(channel_id)
        except discord.HTTPException:
            log.exception("Could not resolve channel %s for deactivated ticket panel %s.", channel_id, panel_id)
            return panel_id, was_active, False
    if not isinstance(channel, discord.TextChannel):
        return panel_id, was_active, False
    try:
        message = await channel.fetch_message(message_id)
        await message.edit(view=build_ticket_panel_view(panel_id, disabled=True))
        return panel_id, was_active, True
    except discord.HTTPException:
        log.exception("Ticket panel %s is deactivated in the database, but its message could not be updated.", panel_id)
        return panel_id, was_active, False


async def handle_ticket_panel_component(bot, interaction: discord.Interaction) -> bool:
    """Handle a persistent panel button; return False for unrelated components."""
    data = interaction.data if isinstance(interaction.data, dict) else {}
    panel_id = parse_ticket_panel_custom_id(data.get("custom_id"))
    if panel_id is None:
        return False
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild, actor = interaction.guild, interaction.user
    if panel_id == 0 or guild is None or interaction.message is None or interaction.channel_id is None:
        await interaction.followup.send("This ticket panel is invalid or unavailable.", ephemeral=True)
        return True
    if not isinstance(actor, discord.Member) or actor.bot:
        await interaction.followup.send("Bots and non-member accounts cannot open tickets.", ephemeral=True)
        return True
    database = getattr(bot, "database", None)
    if database is None:
        await interaction.followup.send("Ticket service is temporarily unavailable.", ephemeral=True)
        return True
    try:
        async with database.session() as session:
            service = CommunityWorkflowService(session)
            panel = await service.ticket_panel(panel_id, guild.id, interaction.channel_id, interaction.message.id)
            settings = await service.ticket_settings(guild.id)
            existing = await session.scalar(select(CommunityTicket).where(
                CommunityTicket.guild_id == guild.id,
                CommunityTicket.opener_id == actor.id,
                CommunityTicket.status == "open",
            ))
        if panel is None:
            await interaction.followup.send("This ticket panel is no longer active.", ephemeral=True)
            return True
        if settings is None or settings.category_id is None or settings.staff_role_id is None:
            await interaction.followup.send("Ticket configuration is incomplete. Contact a server manager.", ephemeral=True)
            return True
        if existing is not None:
            await interaction.followup.send(f"You already have an open ticket: <#{existing.channel_id}>.", ephemeral=True)
            return True
        category, staff_role = guild.get_channel(settings.category_id), guild.get_role(settings.staff_role_id)
        if not isinstance(category, discord.CategoryChannel) or staff_role is None or staff_role.is_default() or staff_role.managed:
            await interaction.followup.send("Ticket configuration is invalid. Contact a server manager.", ephemeral=True)
            return True
        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_channels:
            await interaction.followup.send("Calypsa needs Manage Channels to create private ticket channels.", ephemeral=True)
            return True
        safe_name = re.sub(r"[^a-z0-9-]+", "-", actor.name.lower()).strip("-")[:35] or "member"
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            actor: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True),
            staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True),
            bot_member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True),
        }
        channel = None
        try:
            channel = await guild.create_text_channel(
                name=f"ticket-{safe_name}", category=category, overwrites=overwrites,
                topic=f"Calypsa ticket for user {actor.id}; opened from panel {panel_id}",
                reason=f"Ticket opened from panel by {actor.id}",
            )
            await channel.send(
                f"{actor.mention} {staff_role.mention} — your ticket is open. A staff member will be with you shortly.",
                allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False),
            )
            async with database.session() as session:
                item = await CommunityWorkflowService(session).create_ticket(guild.id, channel.id, actor.id)
        except IntegrityError:
            cleanup_ok = True
            if channel is not None:
                cleanup_ok = await _cleanup_created_channel(bot, guild, actor, channel, "Ticket panel open-ticket race compensation")
            async with database.session() as session:
                existing = await session.scalar(select(CommunityTicket).where(
                    CommunityTicket.guild_id == guild.id,
                    CommunityTicket.opener_id == actor.id,
                    CommunityTicket.status == "open",
                ))
            if not cleanup_ok and channel is not None:
                await interaction.followup.send(f"An open ticket already exists, but the extra channel <#{channel.id}> could not be removed. Ask staff to inspect it.", ephemeral=True)
            elif existing is not None:
                await interaction.followup.send(f"You already have an open ticket: <#{existing.channel_id}>.", ephemeral=True)
            else:
                await interaction.followup.send("An open ticket already exists or is being created. Check your ticket list shortly.", ephemeral=True)
            return True
        except asyncio.CancelledError:
            if channel is not None:
                try:
                    verified, persisted = await asyncio.shield(_verify_ticket_persistence(database, channel.id))
                    if verified and persisted is None:
                        await asyncio.shield(channel.delete(reason="Cancelled unpersisted ticket panel creation"))
                    elif verified and persisted is not None:
                        audit_event = getattr(bot, "_audit_event", None)
                        if callable(audit_event):
                            await asyncio.shield(audit_event(
                                guild, "ticket_opened", actor_id=actor.id, target_id=actor.id,
                                channel_id=channel.id, resource_type="community_ticket",
                                resource_id=persisted.id,
                                details={"ticket_id": persisted.id, "reason_length": 0, "source": "panel", "panel_id": panel_id},
                            ))
                    else:
                        log.error(
                            "Ticket channel %s retained after cancellation because persistence could not be verified.",
                            channel.id,
                        )
                except Exception:
                    log.exception("Could not safely reconcile ticket channel %s after cancellation.", channel.id)
            raise
        except Exception:
            log.exception("Ticket panel channel creation failed in guild %s.", guild.id)
            if channel is None:
                await interaction.followup.send("The ticket could not be created. Please try again later.", ephemeral=True)
                return True
            verified, persisted = await _verify_ticket_persistence(database, channel.id)
            if not verified:
                await interaction.followup.send(
                    f"The ticket creation outcome is uncertain. Channel <#{channel.id}> was retained to protect any saved ticket; ask staff to verify it before retrying.",
                    ephemeral=True,
                )
                return True
            if persisted is not None:
                # The commit may have succeeded even though its response failed.
                # Keep the channel and continue with the normal audit/success path.
                item = persisted
            else:
                cleanup_ok = await _cleanup_created_channel(
                    bot, guild, actor, channel, "Failed unpersisted ticket panel creation compensation",
                )
                if not cleanup_ok:
                    await interaction.followup.send(
                        f"The ticket could not be saved and temporary channel <#{channel.id}> remains. Ask staff to inspect it.",
                        ephemeral=True,
                    )
                else:
                    await interaction.followup.send("The ticket could not be created. Please try again later.", ephemeral=True)
                return True
        audit_event = getattr(bot, "_audit_event", None)
        if callable(audit_event):
            try:
                await audit_event(
                    guild, "ticket_opened", actor_id=actor.id, target_id=actor.id,
                    channel_id=channel.id, resource_type="community_ticket", resource_id=item.id,
                    details={"ticket_id": item.id, "reason_length": 0, "source": "panel", "panel_id": panel_id},
                )
            except Exception:
                log.exception("Could not audit ticket panel opening for channel %s.", channel.id)
        await interaction.followup.send(f"Your ticket has been created: {channel.mention}.", ephemeral=True)
    except Exception:
        log.exception("Ticket panel interaction failed in guild %s.", guild.id)
        await interaction.followup.send("The ticket panel could not be processed. Please contact a server manager.", ephemeral=True)
    return True
