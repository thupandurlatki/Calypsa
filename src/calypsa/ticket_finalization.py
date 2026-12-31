"""Actor-bound, explicit confirmation for retrying closed ticket channel deletion."""
from __future__ import annotations

import asyncio
import logging

import discord

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.rbac import RBACService, Subject

log = logging.getLogger(__name__)


async def resolve_closed_ticket_channel(
    guild: discord.Guild, channel_id: int,
) -> discord.TextChannel | None:
    channel = guild.get_channel(channel_id)
    if channel is None:
        try:
            channel = await guild.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id:
        return None
    return channel


class TicketChannelFinalizationView(discord.ui.View):
    """One-shot, actor-bound confirmation; no ticket data is deleted or altered."""

    def __init__(
        self, *, bot, database, guild: discord.Guild, ticket_id: int,
        channel_id: int, actor_id: int, opener_id: int,
    ) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.database = database
        self.guild = guild
        self.guild_id = guild.id
        self.ticket_id = ticket_id
        self.channel_id = channel_id
        self.actor_id = actor_id
        self.opener_id = opener_id
        self.message: discord.Message | None = None
        self._resolved = False
        self._lock = asyncio.Lock()

    def _disable_all_items(self) -> None:
        """Disable every component using the stable discord.py Item API."""
        for item in self.children:
            if hasattr(item, "disabled"):
                item.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.actor_id:
            await interaction.response.send_message(
                "Only the staff member who requested this confirmation can use it.",
                ephemeral=True,
            )
            return False
        if interaction.guild is not None and interaction.guild.id != self.guild_id:
            await interaction.response.send_message(
                "This confirmation belongs to another server.",
                ephemeral=True,
            )
            return False
        return True

    async def _current_actor_is_authorized(self) -> bool:
        member = self.guild.get_member(self.actor_id)
        if member is None:
            try:
                member = await self.guild.fetch_member(self.actor_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return False
        if member is None:
            return False
        try:
            async with self.database.session() as session:
                subject = Subject(
                    guild_id=self.guild_id,
                    user_id=self.actor_id,
                    is_guild_owner=self.actor_id == getattr(self.guild, "owner_id", None),
                )
                return (await RBACService(session).check(subject, "community.manage")).allowed
        except Exception:
            log.exception("Could not revalidate staff access for ticket %s finalization.", self.ticket_id)
            return False

    async def _audit(
        self, action: str, *, error_type: str | None = None,
    ) -> None:
        audit_event = getattr(self.bot, "_audit_event", None)
        if not callable(audit_event):
            return
        details = {"ticket_id": self.ticket_id, "confirmation_received": True}
        if error_type is not None:
            details["error_type"] = error_type
        try:
            await audit_event(
                self.guild, action, actor_id=self.actor_id, target_id=self.opener_id,
                channel_id=self.channel_id, resource_type="community_ticket",
                resource_id=self.ticket_id, details=details,
            )
        except Exception:
            log.exception("Ticket channel finalization audit event failed for ticket %s.", self.ticket_id)

    async def on_timeout(self) -> None:
        self._disable_all_items()
        if self.message is not None:
            try:
                await self.message.edit(
                    content="Ticket finalization confirmation expired. No channel was deleted.",
                    view=self,
                )
            except discord.HTTPException:
                pass

    async def _finish(self, interaction: discord.Interaction, content: str) -> None:
        try:
            await interaction.edit_original_response(content=content, view=None)
        except discord.HTTPException:
            log.warning("Could not update ticket finalization response for ticket %s.", self.ticket_id, exc_info=True)

    @discord.ui.button(label="Confirm channel deletion", style=discord.ButtonStyle.danger)
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button,
    ) -> None:
        async with self._lock:
            if self._resolved:
                try:
                    await interaction.response.send_message(
                        "This confirmation has already been resolved. Run ticket finalize again if needed.",
                        ephemeral=True,
                    )
                except discord.HTTPException:
                    log.warning("Could not acknowledge duplicate finalization click for ticket %s.", self.ticket_id)
                return
            self._resolved = True
            self._disable_all_items()
            self.stop()
        try:
            await interaction.response.edit_message(
                content="Rechecking the closed ticket and channel before deletion…",
                view=self,
            )
        except discord.HTTPException:
            log.warning("Could not acknowledge finalization click for ticket %s; no deletion attempted.", self.ticket_id, exc_info=True)
            return

        try:
            async with asyncio.timeout(10):
                async with self.database.session() as session:
                    item = await CommunityWorkflowService(session).ticket_for_finalization(
                        self.guild_id, self.ticket_id,
                    )
                actor_authorized = await self._current_actor_is_authorized()
        except ValueError:
            item = None
            actor_authorized = False
        except TimeoutError:
            await self._finish(
                interaction,
                "Verification timed out. No channel was deleted; run the command again to retry.",
            )
            return
        except Exception:
            log.exception("Could not revalidate closed ticket %s for cleanup.", self.ticket_id)
            item = None
            actor_authorized = False

        if item is None or item.channel_id != self.channel_id:
            await self._finish(
                interaction,
                "This ticket is no longer eligible for cleanup. No channel was deleted.",
            )
            return
        if not actor_authorized:
            await self._finish(
                interaction,
                "Your community.manage access is no longer valid. No channel was deleted.",
            )
            return
        channel = await resolve_closed_ticket_channel(self.guild, self.channel_id)
        if channel is None:
            await self._finish(
                interaction,
                "The closed ticket channel is missing or unavailable. No deletion was attempted.",
            )
            return
        me = self.guild.me
        if me is None or not channel.permissions_for(me).manage_channels:
            await self._finish(
                interaction,
                "Manage Channels permission is no longer available. No deletion was attempted.",
            )
            return
        await self._audit("ticket_channel_delete_retry_requested")
        try:
            await channel.delete(reason=f"Calypsa staff-confirmed cleanup for closed ticket #{self.ticket_id}")
        except (discord.Forbidden, discord.HTTPException) as exc:
            await self._audit("ticket_channel_delete_retry_failed", error_type=type(exc).__name__)
            await self._finish(
                interaction,
                "Discord rejected channel deletion. The closed ticket record and transcript remain intact; staff can retry later.",
            )
            return
        await self._audit("ticket_channel_delete_retried")
        await self._finish(
            interaction,
            f"Closed ticket #{self.ticket_id} channel deleted. Its ticket record and transcript were preserved.",
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(
        self, interaction: discord.Interaction, button: discord.ui.Button,
    ) -> None:
        async with self._lock:
            if self._resolved:
                try:
                    await interaction.response.send_message(
                        "This confirmation has already been resolved.",
                        ephemeral=True,
                    )
                except discord.HTTPException:
                    log.warning("Could not acknowledge duplicate cancellation click for ticket %s.", self.ticket_id)
                return
            self._resolved = True
            self._disable_all_items()
            self.stop()
        try:
            await interaction.response.edit_message(
                content="Ticket finalization cancelled. No changes were made.",
                view=self,
            )
        except discord.HTTPException:
            log.warning("Could not acknowledge ticket finalization cancellation for ticket %s.", self.ticket_id, exc_info=True)
