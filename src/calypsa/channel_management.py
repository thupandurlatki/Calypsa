"""Permission-checked channel management with reversible permission locks."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import discord
import logging
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, ChannelLockState, ChannelLockdownSlowmodeState
from calypsa.rbac import RBACService, Subject

log = logging.getLogger(__name__)


class ChannelManagementError(Exception):
    """Raised when a channel action is unsafe, unsupported or unauthorized."""


def _discord_outcome_is_ambiguous(error: discord.HTTPException) -> bool:
    """Treat timeouts/server errors as ambiguous external side-effect outcomes."""
    status = getattr(error, "status", None)
    return type(status) is not int or status == 408 or status >= 500


def lockdown_channel_order(channels):
    """Lock ordinary channels before categories during a full-server lockdown.

    Category overwrites propagate to synchronized child channels. Locking a
    category first can make a child appear already locked when its recovery
    snapshot is captured, causing disable to restore the temporary lockdown
    overwrite instead of the child's original state. Stable sorting keeps the
    existing order within each group while ensuring categories are processed last.
    """
    return sorted(channels, key=lambda channel: isinstance(channel, discord.CategoryChannel))


def is_slowmode_channel(channel: object) -> bool:
    """Return whether a real Discord channel exposes channel slowmode controls.

    MediaChannel subclasses ForumChannel in current discord.py releases. Use a
    guarded lookup so importing this module remains safe on older versions.
    """
    forum_type = getattr(discord, "ForumChannel", None)
    supported_types = (discord.TextChannel, forum_type) if isinstance(forum_type, type) else (discord.TextChannel,)
    return isinstance(channel, supported_types)


class ChannelManagementService:
    REQUIRED_PERMISSIONS = {
        "purge": "channels.purge",
        "lock": "channels.lock",
        "unlock": "channels.unlock",
        "slowmode": "channels.slowmode",
        "lockdown": "channels.lockdown",
    }

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.rbac = RBACService(session)

    async def _authorize(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, action: str,
        discord_permission: str, *, allow_lockdown: bool = False,
    ) -> discord.Member:
        if action not in self.REQUIRED_PERMISSIONS:
            raise ChannelManagementError("Unsupported channel action.")
        actor_guild = getattr(actor, "guild", None)
        if actor_guild is not None and actor_guild.id != channel.guild.id:
            raise ChannelManagementError("Actor and channel must belong to the same server.")
        bot_member = channel.guild.me
        if bot_member is None:
            raise ChannelManagementError("Bot member is unavailable in this server.")
        if not getattr(channel.permissions_for(actor), discord_permission):
            raise ChannelManagementError(f"You need Discord {discord_permission} permission in this channel.")
        if not getattr(channel.permissions_for(bot_member), discord_permission):
            raise ChannelManagementError(f"Bot is missing Discord {discord_permission} permission in this channel.")
        subject = Subject(
            guild_id=channel.guild.id,
            user_id=actor.id,
            is_guild_owner=(actor.id == channel.guild.owner_id),
        )
        required_permission = self.REQUIRED_PERMISSIONS[action]
        decision = await self.rbac.check(subject, required_permission)
        if not decision.allowed and allow_lockdown and action in {"lock", "unlock", "slowmode"}:
            # A server-wide lockdown grant authorizes its constituent bulk
            # operations, but does not grant the same per-channel actions.
            decision = await self.rbac.check(subject, "channels.lockdown")
        if not decision.allowed:
            required = (
                f"{required_permission} or channels.lockdown"
                if allow_lockdown and action in {"lock", "unlock", "slowmode"}
                else required_permission
            )
            raise ChannelManagementError(f"Missing Calypsa permission: {required}.")
        return bot_member

    async def _serialize_channel_lock_state(self, guild_id: int, channel_id: int) -> None:
        """Serialize lock/unlock transitions for one channel on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:channel-lock:{guild_id}:{channel_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def purge(
        self, channel: discord.TextChannel, actor: discord.Member, amount: int,
    ) -> int:
        if type(amount) is not int or not 1 <= amount <= 100:
            raise ChannelManagementError("Purge amount must be an integer between 1 and 100.")
        await self._authorize(channel, actor, "purge", "manage_messages")
        if not channel.permissions_for(channel.guild.me).read_message_history:
            raise ChannelManagementError("Bot is missing Discord read_message_history permission.")
        try:
            deleted = await channel.purge(
                limit=amount, reason=f"Requested by {actor} ({actor.id})"
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                raise ChannelManagementError(
                    "Purge outcome is unknown; Discord may have deleted some messages."
                ) from exc
            raise ChannelManagementError("Discord rejected the purge operation.") from exc
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id, event_type="channel_purge",
            resource_type="discord_channel", resource_id=channel.id,
            actor_id=actor.id, channel_id=channel.id,
            details={"deleted_count": len(deleted)},
        ))
        await self.session.commit()
        return len(deleted)

    async def lock(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, *,
        allow_lockdown: bool = False,
    ) -> None:
        await self._authorize(
            channel, actor, "lock", "manage_channels", allow_lockdown=allow_lockdown,
        )
        await self._serialize_channel_lock_state(channel.guild.id, channel.id)
        existing = await self.session.scalar(
            select(ChannelLockState).where(
                ChannelLockState.guild_id == channel.guild.id,
                ChannelLockState.channel_id == channel.id,
            )
        )
        if existing is not None:
            raise ChannelManagementError("This channel is already locked by Calypsa.")
        everyone = channel.guild.default_role
        original = channel.overwrites_for(everyone)
        allow, deny = original.pair()
        channel_overwrites = getattr(channel, "overwrites", None)
        # An empty overwrites_for value does not tell us whether an explicit
        # @everyone override existed. Preserve this for category-sync recovery.
        original_overwrite_present = (
            everyone in channel_overwrites
            if isinstance(channel_overwrites, dict)
            else True  # Conservative for older test doubles and adapters.
        )
        state = ChannelLockState(
            guild_id=channel.guild.id,
            channel_id=channel.id,
            original_overwrite={
                "allow": allow.value,
                "deny": deny.value,
                "present": original_overwrite_present,
            },
            locked_by=actor.id,
        )
        self.session.add(state)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            # Keep the database uniqueness constraint as the final guard even
            # when a caller races outside the PostgreSQL advisory-lock path.
            await self.session.rollback()
            raise ChannelManagementError(
                "This channel is already locked by Calypsa."
            ) from exc
        locked = discord.PermissionOverwrite.from_pair(*original.pair())
        # Voice and Stage channels also expose embedded text chat. A lock must
        # disable those message paths as well as audio/video participation.
        text_chat_permissions = (
            "send_messages", "send_messages_in_threads",
            "create_public_threads", "create_private_threads",
        )
        voice_permissions = (
            "connect", "speak", "stream", "use_voice_activation",
            "use_soundboard", "use_external_sounds", "use_embedded_activities",
            "send_voice_messages",
        )
        # Apply the relevant deny permissions for each Discord channel family.
        permission_names: tuple[str, ...]
        if isinstance(channel, (discord.TextChannel, discord.ForumChannel, getattr(discord, "MediaChannel", discord.ForumChannel))):
            permission_names = text_chat_permissions
        elif isinstance(channel, discord.StageChannel):
            permission_names = (
                *text_chat_permissions, "connect", "speak", "stream",
                "use_voice_activation", "request_to_speak",
            )
        elif isinstance(channel, discord.VoiceChannel):
            permission_names = (*text_chat_permissions, *voice_permissions)
        elif isinstance(channel, discord.CategoryChannel):
            # Category overwrites apply to every child type, so cover both
            # embedded text chat and the complete voice/stage interaction set.
            permission_names = (
                *text_chat_permissions, *voice_permissions, "request_to_speak",
            )
        else:
            permission_names = ("send_messages", "connect")
        for permission_name in permission_names:
            if hasattr(locked, permission_name):
                setattr(locked, permission_name, False)
        try:
            await channel.set_permissions(
                everyone, overwrite=locked,
                reason=f"Channel locked by {actor} ({actor.id}) via Calypsa",
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                status = getattr(exc, "status", None)
                self.session.add(AuditLogEntry(
                    guild_id=channel.guild.id,
                    event_type="channel_lock_outcome_unknown",
                    resource_type="discord_channel",
                    resource_id=channel.id,
                    actor_id=actor.id,
                    channel_id=channel.id,
                    details={"discord_status": status, "saved_original_overwrite": True},
                ))
                await self.session.commit()
                raise ChannelManagementError(
                    "Discord lock outcome is unknown; saved original overwrite state was retained. "
                    "Inspect the channel before deciding whether to unlock."
                ) from exc
            await self.session.delete(state)
            await self.session.commit()
            raise ChannelManagementError("Discord rejected the channel lock; no lock state was retained.") from exc
        except Exception as exc:
            # Non-HTTP transport/runtime failures are also ambiguous after the
            # request may have reached Discord. Preserve recovery state.
            log.exception("Channel lock outcome is unknown for channel ID %s.", channel.id)
            self.session.add(AuditLogEntry(
                guild_id=channel.guild.id,
                event_type="channel_lock_outcome_unknown",
                resource_type="discord_channel",
                resource_id=channel.id,
                actor_id=actor.id,
                channel_id=channel.id,
                details={
                    "discord_status": None,
                    "saved_original_overwrite": True,
                    "error_type": type(exc).__name__[:100],
                },
            ))
            await self.session.commit()
            raise ChannelManagementError(
                "Discord lock outcome is unknown; saved original overwrite state was retained. "
                "Inspect the channel before deciding whether to unlock."
            ) from exc
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id, event_type="channel_lock",
            resource_type="discord_channel", resource_id=channel.id,
            actor_id=actor.id, channel_id=channel.id,
            details={"saved_original_overwrite": True},
        ))
        await self.session.commit()

    async def unlock(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, *,
        allow_lockdown: bool = False,
    ) -> None:
        await self._authorize(
            channel, actor, "unlock", "manage_channels", allow_lockdown=allow_lockdown,
        )
        await self._serialize_channel_lock_state(channel.guild.id, channel.id)
        state = await self.session.scalar(
            select(ChannelLockState).where(
                ChannelLockState.guild_id == channel.guild.id,
                ChannelLockState.channel_id == channel.id,
            ).with_for_update()
        )
        if state is None:
            raise ChannelManagementError("No saved Calypsa lock state exists for this channel.")
        values = state.original_overwrite
        if (
            not isinstance(values, dict)
            or set(values) not in ({"allow", "deny"}, {"allow", "deny", "present"})
            or (
                "present" in values
                and type(values.get("present")) is not bool
            )
            or any(
                type(values.get(key)) is not int
                or not 0 <= values[key] <= (1 << 64) - 1
                for key in ("allow", "deny")
            )
        ):
            raise ChannelManagementError(
                "Saved channel overwrite is malformed; state was preserved for manual inspection."
            )
        # Legacy rows have only allow/deny bits; keep their historic restore behavior.
        overwrite = (
            discord.PermissionOverwrite.from_pair(
                discord.Permissions(values["allow"]),
                discord.Permissions(values["deny"]),
            )
            if values.get("present", True)
            else None
        )
        try:
            await channel.set_permissions(
                channel.guild.default_role, overwrite=overwrite,
                reason=f"Channel unlocked by {actor} ({actor.id}) via Calypsa",
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                status = getattr(exc, "status", None)
                self.session.add(AuditLogEntry(
                    guild_id=channel.guild.id,
                    event_type="channel_unlock_outcome_unknown",
                    resource_type="discord_channel",
                    resource_id=channel.id,
                    actor_id=actor.id,
                    channel_id=channel.id,
                    details={"discord_status": status, "saved_original_overwrite": True},
                ))
                await self.session.commit()
                raise ChannelManagementError(
                    "Discord unlock outcome is unknown; saved state was retained. "
                    "Inspect the channel before retrying."
                ) from exc
            raise ChannelManagementError("Discord rejected the unlock; saved state was preserved.") from exc
        except Exception as exc:
            log.exception("Channel unlock outcome is unknown for channel ID %s.", channel.id)
            self.session.add(AuditLogEntry(
                guild_id=channel.guild.id,
                event_type="channel_unlock_outcome_unknown",
                resource_type="discord_channel",
                resource_id=channel.id,
                actor_id=actor.id,
                channel_id=channel.id,
                details={
                    "discord_status": None,
                    "saved_original_overwrite": True,
                    "error_type": type(exc).__name__[:100],
                },
            ))
            await self.session.commit()
            raise ChannelManagementError(
                "Discord unlock outcome is unknown; saved state was retained. "
                "Inspect the channel before retrying."
            ) from exc
        await self.session.delete(state)
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id, event_type="channel_unlock",
            resource_type="discord_channel", resource_id=channel.id,
            actor_id=actor.id, channel_id=channel.id,
            details={"restored_original_overwrite": True},
        ))
        await self.session.commit()

    async def unlock_all(
        self, guild: discord.Guild, actor: discord.Member, *,
        allow_lockdown: bool = False,
    ) -> tuple[int, list[str]]:
        """Restore every saved Calypsa lock in a server, preserving failed states."""
        channel_ids = list((await self.session.scalars(
            select(ChannelLockState.channel_id).where(ChannelLockState.guild_id == guild.id)
            .order_by(ChannelLockState.id)
        )).all())
        restored = 0
        failures: list[str] = []
        for channel_id in channel_ids:
            channel = guild.get_channel(channel_id)
            if channel is None:
                failures.append(f"Channel ID {channel_id}: channel no longer exists; saved state retained.")
                continue
            try:
                await self.unlock(channel, actor, allow_lockdown=allow_lockdown)
                restored += 1
            except ChannelManagementError as exc:
                failures.append(f"{channel.name}: {exc}")
            except Exception:
                failures.append(f"{channel.name}: unexpected error; saved state retained.")
        return restored, failures

    async def slowmode(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, seconds: int, *,
        allow_lockdown: bool = False,
    ) -> None:
        if type(seconds) is not int or not 0 <= seconds <= 21600:
            raise ChannelManagementError("Slowmode must be an integer between 0 and 21600 seconds.")
        # Preserve the long-standing authorization boundary before rejecting a
        # real Discord channel type. Non-Discord adapters used by service tests
        # remain duck-typed; real voice/stage/category channels fail closed.
        actor_guild = getattr(actor, "guild", None)
        if actor_guild is not None and actor_guild.id != channel.guild.id:
            raise ChannelManagementError("Actor and channel must belong to the same server.")
        if isinstance(channel, discord.abc.GuildChannel) and not is_slowmode_channel(channel):
            raise ChannelManagementError(
                "Slowmode is only supported in text, announcement, forum and media channels."
            )
        await self._authorize(
            channel, actor, "slowmode", "manage_channels", allow_lockdown=allow_lockdown,
        )
        edit_values: dict[str, int] = {"slowmode_delay": seconds}
        if isinstance(channel, discord.ForumChannel):
            edit_values["default_thread_slowmode_delay"] = seconds
        try:
            await channel.edit(
                **edit_values,
                reason=f"Slowmode changed by {actor} ({actor.id}) via Calypsa",
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                status = getattr(exc, "status", None)
                self.session.add(AuditLogEntry(
                    guild_id=channel.guild.id,
                    event_type="channel_slowmode_outcome_unknown",
                    resource_type="discord_channel",
                    resource_id=channel.id,
                    actor_id=actor.id,
                    channel_id=channel.id,
                    details={
                        "discord_status": status,
                        "slowmode_seconds": seconds,
                    },
                ))
                await self.session.commit()
                raise ChannelManagementError(
                    "Discord slowmode outcome is unknown; inspect the channel before retrying."
                ) from exc
            raise ChannelManagementError("Discord rejected the slowmode update.") from exc
        except Exception as exc:
            log.exception("Slowmode outcome is unknown for channel ID %s.", channel.id)
            self.session.add(AuditLogEntry(
                guild_id=channel.guild.id,
                event_type="channel_slowmode_outcome_unknown",
                resource_type="discord_channel",
                resource_id=channel.id,
                actor_id=actor.id,
                channel_id=channel.id,
                details={
                    "discord_status": None,
                    "slowmode_seconds": seconds,
                    "error_type": type(exc).__name__[:100],
                },
            ))
            await self.session.commit()
            raise ChannelManagementError(
                "Discord slowmode outcome is unknown; inspect the channel before retrying."
            ) from exc
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id, event_type="channel_slowmode",
            resource_type="discord_channel", resource_id=channel.id,
            actor_id=actor.id, channel_id=channel.id,
            details={"slowmode_seconds": seconds},
        ))
        await self.session.commit()

    async def _serialize_lockdown_slowmode_state(self, guild_id: int, channel_id: int) -> None:
        """Serialize emergency slowmode backup/apply/restore transitions across workers."""
        if self.session.get_bind().dialect.name != "postgresql":
            return
        lock_name = f"calypsa:lockdown-slowmode:{guild_id}:{channel_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def lockdown_slowmode(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, seconds: int,
    ) -> bool:
        """Apply server-wide slowmode; return False when zero has no saved state to restore."""
        if type(seconds) is not int or not 0 <= seconds <= 21600:
            raise ChannelManagementError("Slowmode must be an integer between 0 and 21600 seconds.")
        if not is_slowmode_channel(channel):
            raise ChannelManagementError(
                "Global slowmode only supports text, announcement, forum and media channels."
            )
        if seconds == 0:
            # End the global override by restoring saved values; do not wipe a
            # pre-existing channel slowmode that was present before lockdown.
            return await self.restore_lockdown_slowmode(channel, actor, allow_lockdown=True)
        await self._authorize(channel, actor, "slowmode", "manage_channels", allow_lockdown=True)
        await self._serialize_lockdown_slowmode_state(channel.guild.id, channel.id)
        state = await self.session.scalar(
            select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == channel.guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            ).with_for_update()
        )
        if state is not None:
            raise ChannelManagementError(
                "A global slowmode backup already exists for this channel. "
                "Use lockdown slow 0 or lockdown disable to restore it before applying another value."
            )
        created_state = False
        if state is None and seconds > 0:
            state = ChannelLockdownSlowmodeState(
                guild_id=channel.guild.id,
                channel_id=channel.id,
                original_slowmode_delay=int(getattr(channel, "slowmode_delay", 0) or 0),
                original_default_thread_slowmode_delay=(
                    int(getattr(channel, "default_thread_slowmode_delay", 0) or 0)
                    if isinstance(channel, discord.ForumChannel) else None
                ),
                locked_by=actor.id,
                status="applying",
            )
            self.session.add(state)
            # Persist the recovery point before the external Discord mutation.
            # The PostgreSQL advisory lock serializes normal production writes;
            # the unique constraint remains the final guard for concurrent
            # SQLite/test or future supported-dialect calls.
            try:
                await self.session.commit()
            except IntegrityError as exc:
                await self.session.rollback()
                existing = await self.session.scalar(
                    select(ChannelLockdownSlowmodeState).where(
                        ChannelLockdownSlowmodeState.guild_id == channel.guild.id,
                        ChannelLockdownSlowmodeState.channel_id == channel.id,
                    )
                )
                if existing is not None:
                    raise ChannelManagementError(
                        "A global slowmode backup already exists for this channel. "
                        "Restore it before applying another global value."
                    ) from exc
                raise ChannelManagementError(
                    "Could not safely persist the global slowmode recovery point; Discord was not changed."
                ) from exc
            created_state = True

        edit_values: dict[str, int] = {"slowmode_delay": seconds}
        if isinstance(channel, discord.ForumChannel):
            # Forum/media channels expose both post creation slowmode and the
            # default slowmode assigned to newly-created threads.
            edit_values["default_thread_slowmode_delay"] = seconds
        try:
            await channel.edit(
                **edit_values,
                reason=f"Server-wide slowmode changed by {actor} ({actor.id}) via Calypsa",
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                if state is not None:
                    state.status = "active"
                self.session.add(AuditLogEntry(
                    guild_id=channel.guild.id,
                    event_type="channel_lockdown_slowmode_outcome_unknown",
                    resource_type="discord_channel",
                    resource_id=channel.id,
                    actor_id=actor.id,
                    channel_id=channel.id,
                    details={"discord_status": getattr(exc, "status", None), "slowmode_seconds": seconds},
                ))
                await self.session.commit()
                raise ChannelManagementError(
                    "Server-wide slowmode outcome is unknown; the original values were retained. Inspect before retrying."
                ) from exc
            if created_state and state is not None:
                await self.session.delete(state)
                await self.session.commit()
            raise ChannelManagementError(
                "Discord rejected the server-wide slowmode update; original values were preserved."
            ) from exc
        except Exception as exc:
            log.exception("Server-wide slowmode outcome is unknown for channel %s.", channel.id)
            if state is not None:
                state.status = "active"
            self.session.add(AuditLogEntry(
                guild_id=channel.guild.id,
                event_type="channel_lockdown_slowmode_outcome_unknown",
                resource_type="discord_channel",
                resource_id=channel.id,
                actor_id=actor.id,
                channel_id=channel.id,
                details={"discord_status": None, "slowmode_seconds": seconds, "error_type": type(exc).__name__[:100]},
            ))
            await self.session.commit()
            raise ChannelManagementError(
                "Server-wide slowmode outcome is unknown; the original values were retained. Inspect before retrying."
            ) from exc
        if state is not None:
            state.status = "active"
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id,
            event_type="channel_lockdown_slowmode",
            resource_type="discord_channel",
            resource_id=channel.id,
            actor_id=actor.id,
            channel_id=channel.id,
            details={"slowmode_seconds": seconds, "original_values_saved": state is not None},
        ))
        await self.session.commit()
        return True

    async def restore_lockdown_slowmode(
        self, channel: discord.abc.GuildChannel, actor: discord.Member, *,
        allow_lockdown: bool = True,
    ) -> bool:
        """Restore one channel's pre-lockdown slowmode values, retaining state on failure."""
        if not is_slowmode_channel(channel):
            raise ChannelManagementError(
                "Saved slowmode restoration requires a text, announcement, forum or media channel."
            )
        await self._authorize(channel, actor, "slowmode", "manage_channels", allow_lockdown=allow_lockdown)
        await self._serialize_lockdown_slowmode_state(channel.guild.id, channel.id)
        state = await self.session.scalar(
            select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == channel.guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            ).with_for_update()
        )
        if state is None:
            return False
        if state.status == "applying":
            started_at = state.created_at
            if started_at is None or not isinstance(started_at, datetime):
                raise ChannelManagementError(
                    "A global slowmode update is still pending; its start time is unavailable, so the backup was retained."
                )
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=UTC)
            if datetime.now(UTC) - started_at < timedelta(minutes=5):
                raise ChannelManagementError(
                    "A global slowmode update is still in progress. Retry lockdown disable after it completes; "
                    "if the bot stopped during the update, retry after five minutes for safe recovery."
                )
            # The original apply did not finish its state transition. After the
            # bounded recovery window it is no longer treated as an active call.
            state.status = "active"
        elif state.status != "active":
            raise ChannelManagementError(
                "Saved global slowmode state has an unsupported status; the backup was retained for inspection."
            )
        if type(state.original_slowmode_delay) is not int or not 0 <= state.original_slowmode_delay <= 21600:
            raise ChannelManagementError(
                "Saved slowmode state is malformed; it was retained for manual inspection."
            )
        edit_values: dict[str, int] = {"slowmode_delay": state.original_slowmode_delay}
        if isinstance(channel, discord.ForumChannel):
            original_default = state.original_default_thread_slowmode_delay
            if type(original_default) is not int or not 0 <= original_default <= 21600:
                raise ChannelManagementError(
                    "Saved forum thread slowmode state is malformed; it was retained."
                )
            edit_values["default_thread_slowmode_delay"] = original_default
        try:
            await channel.edit(
                **edit_values,
                reason=f"Server-wide slowmode restoration by {actor} ({actor.id}) via Calypsa",
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                self.session.add(AuditLogEntry(
                    guild_id=channel.guild.id,
                    event_type="channel_lockdown_slowmode_restore_unknown",
                    resource_type="discord_channel",
                    resource_id=channel.id,
                    actor_id=actor.id,
                    channel_id=channel.id,
                    details={
                        "discord_status": getattr(exc, "status", None),
                        "original_slowmode_delay": state.original_slowmode_delay,
                        "original_thread_slowmode_delay": state.original_default_thread_slowmode_delay,
                    },
                ))
                await self.session.commit()
                raise ChannelManagementError(
                    "Slowmode restoration outcome is unknown; the saved values were retained."
                ) from exc
            status = getattr(exc, "status", None)
            self.session.add(AuditLogEntry(
                guild_id=channel.guild.id,
                event_type="channel_lockdown_slowmode_restore_failed",
                resource_type="discord_channel",
                resource_id=channel.id,
                actor_id=actor.id,
                channel_id=channel.id,
                details={
                    "discord_status": status,
                    "original_slowmode_delay": state.original_slowmode_delay,
                    "original_thread_slowmode_delay": state.original_default_thread_slowmode_delay,
                },
            ))
            await self.session.commit()
            raise ChannelManagementError(
                f"Discord rejected slowmode restoration (status {status}); saved values were retained."
            ) from exc
        except Exception as exc:
            log.exception("Slowmode restoration outcome is unknown for channel %s.", channel.id)
            self.session.add(AuditLogEntry(
                guild_id=channel.guild.id,
                event_type="channel_lockdown_slowmode_restore_unknown",
                resource_type="discord_channel",
                resource_id=channel.id,
                actor_id=actor.id,
                channel_id=channel.id,
                details={"discord_status": None, "error_type": type(exc).__name__[:100]},
            ))
            await self.session.commit()
            raise ChannelManagementError(
                "Slowmode restoration outcome is unknown; the saved values were retained."
            ) from exc
        await self.session.delete(state)
        self.session.add(AuditLogEntry(
            guild_id=channel.guild.id,
            event_type="channel_lockdown_slowmode_restored",
            resource_type="discord_channel",
            resource_id=channel.id,
            actor_id=actor.id,
            channel_id=channel.id,
            details={
                "restored_slowmode_seconds": edit_values["slowmode_delay"],
                "restored_thread_slowmode_seconds": edit_values.get("default_thread_slowmode_delay"),
                "original_slowmode_delay": state.original_slowmode_delay,
                "original_thread_slowmode_delay": state.original_default_thread_slowmode_delay,
            },
        ))
        await self.session.commit()
        return True

    async def restore_lockdown_slowmodes(
        self, guild: discord.Guild, actor: discord.Member, *,
        allow_lockdown: bool = True,
    ) -> tuple[int, list[str]]:
        """Restore all saved emergency slowmode values in one guild."""
        channel_ids = list((await self.session.scalars(
            select(ChannelLockdownSlowmodeState.channel_id).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
            ).order_by(ChannelLockdownSlowmodeState.id)
        )).all())
        restored = 0
        failures: list[str] = []
        for channel_id in channel_ids:
            channel = guild.get_channel(channel_id)
            if channel is None:
                failures.append(
                    f"Channel ID {channel_id}: channel no longer exists; slowmode backup retained."
                )
                continue
            try:
                if await self.restore_lockdown_slowmode(channel, actor, allow_lockdown=allow_lockdown):
                    restored += 1
            except ChannelManagementError as exc:
                failures.append(f"{getattr(channel, 'name', channel_id)}: {exc}")
            except Exception:
                log.exception("Could not restore lockdown slowmode for channel %s.", channel_id)
                failures.append(
                    f"{getattr(channel, 'name', channel_id)}: unexpected error; backup retained."
                )
        return restored, failures

