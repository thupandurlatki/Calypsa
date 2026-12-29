"""New-member account-age screening and reversible quarantine."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import discord
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildQuarantineSettings, QuarantineRecord
from calypsa.rbac import RBACService, Subject


class QuarantineError(Exception):
    """Raised when a quarantine operation is unsafe or unauthorized."""


MAX_POSTGRES_BIGINT = 9_223_372_036_854_775_807


def _positive_quarantine_id(value: object, field: str) -> int:
    if type(value) is not int or not 1 <= value <= MAX_POSTGRES_BIGINT:
        raise QuarantineError(f"{field} must be a positive Discord snowflake.")
    return value


def _discord_outcome_is_ambiguous(error: discord.HTTPException) -> bool:
    status = getattr(error, "status", None)
    return type(status) is not int or status == 408 or status >= 500


class QuarantineService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _serialize_member_quarantine(self, guild_id: int, user_id: int) -> None:
        """Serialize join-screening side effects for one member on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:quarantine-member:{guild_id}:{user_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_quarantine_settings_configuration(self, guild_id: int) -> None:
        """Serialize concurrent quarantine enable/disable/configure writes for a guild."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:quarantine-settings:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def configure(
        self, guild: discord.Guild, actor: discord.Member,
        role: discord.Role, min_age_days: int,
    ) -> GuildQuarantineSettings:
        _positive_quarantine_id(guild.id, "Guild ID")
        _positive_quarantine_id(actor.id, "Actor ID")
        _positive_quarantine_id(role.id, "Role ID")
        if type(min_age_days) is not int or not 1 <= min_age_days <= 365:
            raise QuarantineError("Account-age threshold must be an integer between 1 and 365 days.")
        if getattr(getattr(actor, "guild", None), "id", None) != guild.id:
            raise QuarantineError("Actor must belong to the configured server.")
        if role.guild.id != guild.id or role.is_default() or role.managed:
            raise QuarantineError("Choose a normal, unmanaged role from this server.")
        bot_member = guild.me
        if bot_member is None:
            raise QuarantineError("Calypsa's server member is not available.")
        if role >= bot_member.top_role:
            raise QuarantineError("The quarantine role must be below Calypsa's highest role.")
        if actor.id != guild.owner_id and role >= actor.top_role:
            raise QuarantineError("The quarantine role must be below your highest role.")
        if not guild.me.guild_permissions.manage_roles:
            raise QuarantineError("Calypsa needs Manage Roles permission.")
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        if not (await RBACService(self.session).check(subject, "automod.manage")).allowed:
            raise QuarantineError("Missing Calypsa permission: automod.manage.")
        # A guild-scoped transaction lock prevents stale concurrent updates and
        # duplicate first-time settings creation.
        await self._serialize_quarantine_settings_configuration(guild.id)
        settings = await self.session.get(GuildQuarantineSettings, guild.id)
        if settings is None:
            settings = GuildQuarantineSettings(
                guild_id=guild.id, quarantine_role_id=role.id,
                min_account_age_days=min_age_days, enabled=True, updated_by=actor.id,
            )
            self.session.add(settings)
        else:
            settings.quarantine_role_id = role.id
            settings.min_account_age_days = min_age_days
            settings.enabled = True
            settings.updated_by = actor.id
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="quarantine_configured", actor_id=actor.id,
            details={"role_id": role.id, "min_account_age_days": min_age_days},
        ))
        await self.session.commit()
        return settings

    async def disable(self, guild: discord.Guild, actor: discord.Member) -> None:
        _positive_quarantine_id(guild.id, "Guild ID")
        _positive_quarantine_id(actor.id, "Actor ID")
        if getattr(getattr(actor, "guild", None), "id", None) != guild.id:
            raise QuarantineError("Actor must belong to the server being configured.")
        subject = Subject(
            guild_id=guild.id,
            user_id=actor.id,
            is_guild_owner=(actor.id == guild.owner_id),
        )
        if not (await RBACService(self.session).check(subject, "automod.manage")).allowed:
            raise QuarantineError("Missing Calypsa permission: automod.manage.")
        # Use the same guild-scoped transaction lock as configure() so
        # concurrent enable/disable operations observe and update one ordered
        # configuration state, including first-time setup races.
        await self._serialize_quarantine_settings_configuration(guild.id)
        settings = await self.session.get(GuildQuarantineSettings, guild.id)
        if settings is None:
            raise QuarantineError("Quarantine screening has not been configured.")
        settings.enabled = False
        settings.updated_by = actor.id
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="quarantine_screening_disabled",
            actor_id=actor.id, details={},
        ))
        await self.session.commit()

    async def quarantine_if_new(self, member: discord.Member) -> bool:
        _positive_quarantine_id(member.guild.id, "Guild ID")
        _positive_quarantine_id(member.id, "Member ID")
        if not isinstance(member.created_at, datetime) or member.created_at.utcoffset() is None:
            raise QuarantineError("Member creation time must be timezone-aware.")
        # FOR SHARE lets join events for different members proceed together,
        # while preventing a concurrent configure/disable update from changing
        # the policy before this event has durably established its pending record.
        settings = await self.session.scalar(
            select(GuildQuarantineSettings).where(
                GuildQuarantineSettings.guild_id == member.guild.id,
            ).with_for_update(read=True).execution_options(populate_existing=True)
        )
        if settings is None:
            return False
        if type(settings.enabled) is not bool:
            raise QuarantineError("Stored quarantine enabled flag is malformed.")
        if not settings.enabled:
            return False
        if (
            type(settings.min_account_age_days) is not int
            or not 1 <= settings.min_account_age_days <= 365
        ):
            raise QuarantineError("Stored quarantine account-age threshold is malformed.")
        _positive_quarantine_id(settings.quarantine_role_id, "Configured quarantine role ID")
        if settings.guild_id != member.guild.id:
            raise QuarantineError("Stored quarantine settings belong to another server.")
        if member.id == member.guild.owner_id or member.bot:
            return False
        if datetime.now(UTC) - member.created_at >= timedelta(days=settings.min_account_age_days):
            return False

        role = member.guild.get_role(settings.quarantine_role_id)
        bot_member = member.guild.me
        if role is None or bot_member is None or not bot_member.guild_permissions.manage_roles:
            self.session.add(AuditLogEntry(
                guild_id=member.guild.id, event_type="quarantine_failed",
                target_id=member.id, details={"reason": "role_missing_or_bot_permission"},
            ))
            await self.session.commit()
            raise QuarantineError(
                "Enabled quarantine policy cannot be enforced: the configured role is unavailable "
                "or Calypsa lacks Manage Roles. New-member role assignment has been blocked."
            )
        if role >= bot_member.top_role:
            self.session.add(AuditLogEntry(
                guild_id=member.guild.id, event_type="quarantine_failed",
                target_id=member.id, details={"reason": "role_hierarchy"},
            ))
            await self.session.commit()
            raise QuarantineError(
                "Enabled quarantine policy cannot be enforced because its role is not below "
                "Calypsa's highest role. New-member role assignment has been blocked."
            )

        # Serialize duplicate member-join events before reading or creating state.
        await self._serialize_member_quarantine(member.guild.id, member.id)
        # Persist a recoverable in-flight record before the Discord side effect.
        # An interrupted or ambiguous request can then be resolved by staff.
        record = await self.session.scalar(select(QuarantineRecord).where(
            QuarantineRecord.guild_id == member.guild.id,
            QuarantineRecord.user_id == member.id,
        ).with_for_update())
        if record is not None:
            if not isinstance(record.status, str) or record.status not in {
                "active", "pending", "unknown", "failed", "released"
            }:
                raise QuarantineError("Stored quarantine record status is malformed.")
            if record.status in {"active", "pending", "unknown"}:
                return False
        if record is None:
            record = QuarantineRecord(
                guild_id=member.guild.id,
                user_id=member.id,
                role_id=role.id,
                status="pending",
            )
            self.session.add(record)
        else:
            record.role_id = role.id
            record.status = "pending"
            record.released_by = None
            record.released_at = None
        self.session.add(AuditLogEntry(
            guild_id=member.guild.id,
            event_type="member_quarantine_started",
            target_id=member.id,
            details={"role_id": role.id},
        ))
        await self.session.commit()

        # The pending row is durable before the Discord side effect, so a crash
        # remains recoverable. Re-lock it in a new transaction and keep that row
        # lock until the external role operation and its final state are committed.
        # A concurrent release therefore either wins before this check (and
        # prevents assignment) or waits until assignment is complete (and then
        # removes the role); it cannot report "released" while add_roles is still
        # in flight.
        record = await self.session.scalar(
            select(QuarantineRecord).where(
                QuarantineRecord.guild_id == member.guild.id,
                QuarantineRecord.user_id == member.id,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if record is None or record.status != "pending":
            return False

        try:
            await member.add_roles(role, reason="Calypsa account-age screening")
        except discord.Forbidden:
            record.status = "failed"
            self.session.add(AuditLogEntry(
                guild_id=member.guild.id, event_type="quarantine_failed",
                target_id=member.id, details={"reason": "discord_rejected_role_assignment"},
            ))
            await self.session.commit()
            raise QuarantineError(
                "Discord rejected the quarantine role assignment. New-member role assignment has been blocked."
            )
        except discord.HTTPException as exc:
            if _discord_outcome_is_ambiguous(exc):
                record.status = "unknown"
                self.session.add(AuditLogEntry(
                    guild_id=member.guild.id,
                    event_type="member_quarantine_outcome_unknown",
                    target_id=member.id,
                    details={"role_id": role.id, "discord_status": getattr(exc, "status", None)},
                ))
            else:
                record.status = "failed"
                self.session.add(AuditLogEntry(
                    guild_id=member.guild.id, event_type="quarantine_failed",
                    target_id=member.id,
                    details={
                        "reason": "discord_rejected_role_assignment",
                        "discord_status": getattr(exc, "status", None),
                    },
                ))
            await self.session.commit()
            if not _discord_outcome_is_ambiguous(exc):
                raise QuarantineError(
                    "Discord rejected the quarantine role assignment. New-member role assignment has been blocked."
                ) from exc
            return False
        except Exception as exc:
            record.status = "unknown"
            self.session.add(AuditLogEntry(
                guild_id=member.guild.id,
                event_type="member_quarantine_outcome_unknown",
                target_id=member.id,
                details={"role_id": role.id, "error_type": type(exc).__name__},
            ))
            await self.session.commit()
            return False

        record.status = "active"
        self.session.add(AuditLogEntry(
            guild_id=member.guild.id, event_type="member_quarantined",
            target_id=member.id,
            details={"account_age_days": (datetime.now(UTC) - member.created_at).days,
                     "minimum_age_days": settings.min_account_age_days,
                     "role_id": role.id},
        ))
        await self.session.commit()
        return True

    async def release(self, guild: discord.Guild, actor: discord.Member, target: discord.Member) -> None:
        _positive_quarantine_id(guild.id, "Guild ID")
        _positive_quarantine_id(actor.id, "Actor ID")
        _positive_quarantine_id(target.id, "Target ID")
        if (
            getattr(getattr(actor, "guild", None), "id", None) != guild.id
            or getattr(getattr(target, "guild", None), "id", None) != guild.id
        ):
            raise QuarantineError("Actor and target must both belong to the selected server.")
        subject = Subject(guild_id=guild.id, user_id=actor.id, is_guild_owner=actor.id == guild.owner_id)
        if not (await RBACService(self.session).check(subject, "automod.manage")).allowed:
            raise QuarantineError("Missing Calypsa permission: automod.manage.")
        record = await self.session.scalar(select(QuarantineRecord).where(
            QuarantineRecord.guild_id == guild.id,
            QuarantineRecord.user_id == target.id,
            QuarantineRecord.status.in_(("active", "pending", "unknown")),
        ).with_for_update())
        if record is None:
            raise QuarantineError("This member has no active Calypsa quarantine.")
        _positive_quarantine_id(record.role_id, "Stored quarantine role ID")
        if not isinstance(record.status, str) or record.status not in {
            "active", "pending", "unknown"
        }:
            raise QuarantineError("Stored quarantine record status is malformed.")
        role = guild.get_role(record.role_id)
        if role is not None:
            if actor.id != guild.owner_id and role >= actor.top_role:
                raise QuarantineError(
                    "You cannot manage the quarantine role because it is at or above your highest role."
                )
            if role in target.roles:
                if guild.me is None or role >= guild.me.top_role:
                    raise QuarantineError("Calypsa cannot manage the quarantine role due to role hierarchy.")
            try:
                await target.remove_roles(role, reason=f"Quarantine released by {actor} ({actor.id})")
            except discord.Forbidden as exc:
                raise QuarantineError("Discord rejected the role removal.") from exc
            except discord.HTTPException as exc:
                if _discord_outcome_is_ambiguous(exc):
                    record.status = "unknown"
                    self.session.add(AuditLogEntry(
                        guild_id=guild.id,
                        event_type="member_quarantine_release_outcome_unknown",
                        actor_id=actor.id,
                        target_id=target.id,
                        details={"role_id": record.role_id, "discord_status": getattr(exc, "status", None)},
                    ))
                    await self.session.commit()
                    raise QuarantineError(
                        "Discord quarantine release outcome is unknown; the recovery record was retained."
                    ) from exc
                raise QuarantineError("Discord rejected the role removal; the recovery record was retained.") from exc
            except Exception as exc:
                record.status = "unknown"
                self.session.add(AuditLogEntry(
                    guild_id=guild.id,
                    event_type="member_quarantine_release_outcome_unknown",
                    actor_id=actor.id,
                    target_id=target.id,
                    details={"role_id": record.role_id, "error_type": type(exc).__name__},
                ))
                await self.session.commit()
                raise QuarantineError(
                    "Discord quarantine release outcome is unknown; the recovery record was retained."
                ) from exc
        record.status = "released"
        record.released_by = actor.id
        record.released_at = datetime.now(UTC)
        self.session.add(AuditLogEntry(
            guild_id=guild.id, event_type="member_quarantine_released",
            actor_id=actor.id, target_id=target.id, details={"role_id": record.role_id},
        ))
        await self.session.commit()
