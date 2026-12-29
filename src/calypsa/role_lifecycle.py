"""Persistent Discord role lifecycle services."""
from __future__ import annotations
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import (
    AuditLogEntry, GuildAutoRole, PersistedDiscordRole, ReactionRole, TemporaryDiscordRole,
    GuildPersistentRoleSettings, PersistentDiscordRoleSnapshot, GuildQuarantineSettings, QuarantineRecord,
)

@asynccontextmanager
async def reaction_role_panel_access_lock(
    session: AsyncSession,
    guild_id: int,
    message_id: int,
    *,
    shared: bool,
) -> AsyncIterator[None]:
    """Coordinate panel selection (shared) and panel deletion (exclusive) across services.

    Transaction-level PostgreSQL advisory locks are used because the bot and
    Dashboard API are separate Railway processes. Keep the transaction open
    through the panel read and any role mutation. Deletion commits the mapping
    removal while holding the exclusive lock, then removes the now-inert message.
    Non-PostgreSQL test backends skip the PostgreSQL-specific lock.
    """
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        yield
        return

    lock_name = f"calypsa:reaction-role-panel:guild:{guild_id}:message:{message_id}"
    lock_hash = func.hashtextextended(lock_name, 0)
    acquire = func.pg_advisory_xact_lock_shared if shared else func.pg_advisory_xact_lock

    async with session.begin():
        await session.execute(select(acquire(lock_hash)))
        yield


class RoleLifecycleError(ValueError):
    """Invalid role lifecycle configuration or operation."""


def discord_role_outcome_is_ambiguous(error: object) -> bool:
    """Return whether Discord may have applied a role change despite its response.

    Definite 4xx rejections (including Forbidden and rate limits) did not apply
    the requested mutation. A timeout, missing status, or 5xx can represent a
    lost response after Discord already applied it, so durable expiry tracking
    must be retained.
    """
    status = getattr(error, "status", None)
    return type(status) is not int or status == 408 or status >= 500


def temporary_role_grant_is_safe(
    *, already_has_role: bool, existing_expiry: datetime | None,
) -> bool:
    """Never attach an expiry timer to a role that was already permanent."""
    return not already_has_role or existing_expiry is not None


PERSISTENT_ROLE_BLOCKED_PERMISSION_FLAGS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "manage_webhooks", "ban_members", "kick_members", "moderate_members",
    "manage_messages", "manage_nicknames", "manage_events", "manage_threads",
    "manage_permissions", "manage_emojis_and_stickers", "mention_everyone",
)


def safe_persistent_role_ids(
    roles: object,
    *,
    bot_top_role: object | None,
    excluded_role_ids: set[int] | frozenset[int] = frozenset(),
) -> list[int]:
    """Return roles Calypsa can safely re-apply, excluding temporary and privileged roles."""
    if not isinstance(roles, (list, tuple, set, frozenset)):
        raise RoleLifecycleError("Persistent role input must be a collection of Discord roles.")
    if not isinstance(excluded_role_ids, (set, frozenset)):
        raise RoleLifecycleError("Excluded persistent role IDs must be a set.")
    safe: set[int] = set()
    for role in roles:
        role_id = RoleLifecycleService._validate_id(
            getattr(role, "id", None), "Persistent role ID",
        )
        if role_id in excluded_role_ids:
            continue
        if getattr(role, "managed", True) or getattr(role, "is_default", lambda: True)():
            continue
        if bot_top_role is None:
            continue
        try:
            if role >= bot_top_role:
                continue
        except TypeError:
            continue
        permissions = getattr(role, "permissions", None)
        if permissions is None or any(
            bool(getattr(permissions, flag, False))
            for flag in PERSISTENT_ROLE_BLOCKED_PERMISSION_FLAGS
        ):
            continue
        safe.add(role_id)
    return sorted(safe)


class RoleLifecycleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def validate_legacy_reaction_target(self, guild_id: int, message_id: int) -> None:
        """Reject legacy mappings on messages already owned by an interactive role panel."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        message_id = self._validate_id(message_id, "Message ID")
        await self._serialize_reaction_role_panel_configuration(guild_id, message_id)
        existing_emojis = list((await self.session.scalars(
            select(ReactionRole.emoji).where(
                ReactionRole.guild_id == guild_id,
                ReactionRole.message_id == message_id,
            )
        )).all())
        if any(value.startswith("__calypsa_") for value in existing_emojis):
            raise RoleLifecycleError(
                "This message is already a Calypsa role panel. Add or edit its options in Dashboard instead of creating a legacy reaction mapping."
            )

    @staticmethod
    def _validate_id(
        value: object, label: str, *, maximum: int = 9_223_372_036_854_775_807,
    ) -> int:
        if type(value) is not int or not 1 <= value <= maximum:
            raise RoleLifecycleError(f"{label} must be a positive integer no greater than {maximum}.")
        return value

    @staticmethod
    def _validate_optional_id(value: object | None, label: str) -> int | None:
        if value is None:
            return None
        return RoleLifecycleService._validate_id(value, label)

    async def _serialize_persisted_role_assignment(
        self, guild_id: int, user_id: int, role_id: int,
    ) -> None:
        """Serialize add/remove operations for one persisted member-role pair."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = (
            f"calypsa:persisted-role:guild:{guild_id}:user:{user_id}:role:{role_id}"
        )
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_autorole_configuration(self, guild_id: int) -> None:
        """Serialize first-time autorole setup and clear/update operations on PostgreSQL."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:autorole-configuration:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_reaction_role_panel_configuration(
        self, guild_id: int, message_id: int,
    ) -> None:
        """Coordinate legacy mapping writes with Dashboard panel creation/deletion.

        Use the same transaction-scoped exclusive advisory-lock key as
        reaction_role_panel_access_lock so a legacy mapping cannot be added
        to a message while an interactive panel is being created or deleted.
        """
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:reaction-role-panel:guild:{guild_id}:message:{message_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_reaction_role_configuration(
        self, guild_id: int, message_id: int, emoji: str,
    ) -> None:
        """Serialize one reaction-to-role mapping's create/update/delete lifecycle."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:reaction-role:guild:{guild_id}:message:{message_id}:emoji:{emoji}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def add_persisted_role(self, guild_id: int, user_id: int, role_id: int, actor_id: int) -> PersistedDiscordRole:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        role_id = self._validate_id(role_id, "Role ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        await self._serialize_persisted_role_assignment(guild_id, user_id, role_id)
        values = {
            "guild_id": guild_id, "user_id": user_id, "role_id": role_id, "created_by": actor_id,
        }
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            raise RoleLifecycleError("Database dialect information is unavailable for persistent role persistence.")
        dialect = get_bind().dialect.name
        created = False
        if dialect not in {"postgresql", "sqlite"}:
            raise RoleLifecycleError("Persistent role persistence requires PostgreSQL or SQLite upsert support.")
        insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
        statement = insert_statement(PersistedDiscordRole).values(**values).on_conflict_do_nothing(
            index_elements=[
                PersistedDiscordRole.guild_id,
                PersistedDiscordRole.user_id,
                PersistedDiscordRole.role_id,
            ]
        ).returning(PersistedDiscordRole.id)
        record_id = await self.session.scalar(statement)
        if record_id is not None:
            created = True
            item = await self.session.get(PersistedDiscordRole, record_id)
        else:
            item = await self.session.scalar(select(PersistedDiscordRole).where(
                PersistedDiscordRole.guild_id == guild_id,
                PersistedDiscordRole.user_id == user_id,
                PersistedDiscordRole.role_id == role_id,
            ))
        if item is None:
            raise RoleLifecycleError("Could not persist the role assignment.")
        if created:
            self.session.add(AuditLogEntry(
                guild_id=guild_id, event_type="persisted_role_configured", actor_id=actor_id,
                target_id=user_id, resource_type="discord_role", resource_id=role_id,
                details={"role_id": role_id},
            ))
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def remove_persisted_role(
        self, guild_id: int, user_id: int, role_id: int, actor_id: int | None = None,
    ) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        role_id = self._validate_id(role_id, "Role ID")
        actor_id = self._validate_optional_id(actor_id, "Actor ID")
        await self._serialize_persisted_role_assignment(guild_id, user_id, role_id)
        item = await self.session.scalar(
            select(PersistedDiscordRole).where(
                PersistedDiscordRole.guild_id == guild_id,
                PersistedDiscordRole.user_id == user_id,
                PersistedDiscordRole.role_id == role_id,
            )
        )
        if item is None:
            return False
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="persisted_role_removed", actor_id=actor_id,
            target_id=user_id, resource_type="discord_role", resource_id=role_id,
            details={"role_id": role_id},
        ))
        await self.session.delete(item)
        await self.session.commit()
        return True

    async def list_persisted_roles(
        self, guild_id: int, user_id: int | None = None, *, limit: int = 100,
    ) -> list[PersistedDiscordRole]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 500:
            raise RoleLifecycleError("Persisted role list limit must be between 1 and 500.")
        statement = select(PersistedDiscordRole).where(PersistedDiscordRole.guild_id == guild_id)
        if user_id is not None:
            statement = statement.where(PersistedDiscordRole.user_id == self._validate_id(user_id, "Member ID"))
        rows = await self.session.scalars(
            statement.order_by(PersistedDiscordRole.user_id, PersistedDiscordRole.role_id).limit(limit)
        )
        return list(rows.all())

    async def set_autorole(self, guild_id: int, role_id: int, actor_id: int) -> GuildAutoRole:
        guild_id = self._validate_id(guild_id, "Guild ID")
        role_id = self._validate_id(role_id, "Role ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        await self._serialize_autorole_configuration(guild_id)
        item = await self.session.get(GuildAutoRole, guild_id)
        if item is None:
            item = GuildAutoRole(guild_id=guild_id, role_id=role_id, updated_by=actor_id)
            self.session.add(item)
        else:
            item.role_id, item.updated_by = role_id, actor_id
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="role_autorole_configured", actor_id=actor_id,
            resource_type="discord_role", resource_id=role_id,
            details={"role_id": role_id},
        ))
        await self.session.commit()
        return item

    async def clear_autorole(self, guild_id: int, actor_id: int | None = None) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        actor_id = self._validate_optional_id(actor_id, "Actor ID")
        await self._serialize_autorole_configuration(guild_id)
        item = await self.session.get(GuildAutoRole, guild_id)
        if item is None:
            return False
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="role_autorole_cleared", actor_id=actor_id,
            resource_type="discord_role", resource_id=item.role_id,
            details={"role_id": item.role_id},
        ))
        await self.session.delete(item)
        await self.session.commit()
        return True

    async def get_autorole(self, guild_id: int) -> GuildAutoRole | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        return await self.session.get(GuildAutoRole, guild_id)

    async def add_reaction_role(self, guild_id: int, channel_id: int, message_id: int,
                                emoji: str, role_id: int, actor_id: int) -> ReactionRole:
        guild_id = self._validate_id(guild_id, "Guild ID")
        channel_id = self._validate_id(channel_id, "Channel ID")
        message_id = self._validate_id(message_id, "Message ID")
        role_id = self._validate_id(role_id, "Role ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if not isinstance(emoji, str):
            raise RoleLifecycleError("Emoji must be a string.")
        emoji = emoji.strip()
        if not emoji or len(emoji) > 100:
            raise RoleLifecycleError("Emoji must contain 1–100 characters.")
        # Legacy mappings and interactive panels share one raw-reaction event
        # stream. The locked check prevents the same message from holding both.
        await self.validate_legacy_reaction_target(guild_id, message_id)
        await self._serialize_reaction_role_configuration(guild_id, message_id, emoji)
        item = await self.session.scalar(select(ReactionRole).where(
            ReactionRole.guild_id == guild_id, ReactionRole.message_id == message_id,
            ReactionRole.emoji == emoji).with_for_update())
        if item is None:
            item = ReactionRole(guild_id=guild_id, channel_id=channel_id, message_id=message_id,
                                emoji=emoji, role_id=role_id, created_by=actor_id)
            self.session.add(item)
        else:
            item.channel_id, item.role_id, item.created_by = channel_id, role_id, actor_id
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="reaction_role_configured", actor_id=actor_id,
            channel_id=channel_id, resource_type="discord_role", resource_id=role_id,
            details={"message_id": message_id, "emoji": emoji},
        ))
        await self.session.commit()
        return item

    async def remove_reaction_role(
        self, guild_id: int, message_id: int, emoji: str, actor_id: int | None = None,
    ) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        message_id = self._validate_id(message_id, "Message ID")
        actor_id = self._validate_optional_id(actor_id, "Actor ID")
        if not isinstance(emoji, str):
            raise RoleLifecycleError("Emoji must be a string.")
        clean_emoji = emoji.strip()
        if not clean_emoji or len(clean_emoji) > 100:
            raise RoleLifecycleError("Emoji must contain 1–100 characters.")
        await self._serialize_reaction_role_configuration(guild_id, message_id, clean_emoji)
        item = await self.session.scalar(select(ReactionRole).where(
            ReactionRole.guild_id == guild_id, ReactionRole.message_id == message_id,
            ReactionRole.emoji == clean_emoji).with_for_update())
        if item is None:
            return False
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="reaction_role_removed", actor_id=actor_id,
            channel_id=item.channel_id, resource_type="discord_role", resource_id=item.role_id,
            details={"message_id": message_id, "emoji": clean_emoji},
        ))
        await self.session.delete(item)
        await self.session.commit()
        return True

    async def find_reaction_role(self, guild_id: int, message_id: int, emoji: str) -> ReactionRole | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        message_id = self._validate_id(message_id, "Message ID")
        if not isinstance(emoji, str) or not emoji.strip() or len(emoji.strip()) > 100:
            raise RoleLifecycleError("Emoji must contain 1–100 characters.")
        emoji = emoji.strip()
        matches = list((await self.session.scalars(
            select(ReactionRole).where(
                ReactionRole.guild_id == guild_id,
                ReactionRole.message_id == message_id,
                ReactionRole.emoji.in_([
                    emoji,
                    f"__calypsa_reaction_multi__:{emoji}",
                    f"__calypsa_reaction_unique__:{emoji}",
                ]),
            ).order_by(ReactionRole.id.asc())
        )).all())
        if len(matches) > 1:
            # Older data or a pre-fix direct write may contain a legacy mapping
            # and a panel option for the same visible emoji. Never guess which
            # role the member intended to toggle.
            raise RoleLifecycleError(
                "This reaction matches multiple role mappings. Remove the conflicting legacy mapping or repair the panel before members use it."
            )
        return matches[0] if matches else None

    async def _serialize_temporary_role_assignment(
        self, guild_id: int, user_id: int, role_id: int,
    ) -> None:
        """Serialize grants, failed-grant rollback and expiry for one role/member pair."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = (
            f"calypsa:temporary-role:guild:{guild_id}:user:{user_id}:role:{role_id}"
        )
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def prepare_temporary_role_grant(
        self, guild_id: int, user_id: int, role_id: int,
    ) -> tuple[datetime | None, int | None]:
        """Capture the prior timer under the same lock used by grants and expiry."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        role_id = self._validate_id(role_id, "Role ID")
        await self._serialize_temporary_role_assignment(guild_id, user_id, role_id)
        existing = await self.session.scalar(
            select(TemporaryDiscordRole).where(
                TemporaryDiscordRole.guild_id == guild_id,
                TemporaryDiscordRole.user_id == user_id,
                TemporaryDiscordRole.role_id == role_id,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if existing is None:
            return None, None
        return existing.expires_at, existing.granted_by

    async def grant_temporary_role(self, guild_id: int, user_id: int, role_id: int,
                                   actor_id: int, duration: timedelta) -> TemporaryDiscordRole:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        role_id = self._validate_id(role_id, "Role ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if not isinstance(duration, timedelta) or not timedelta(minutes=1) <= duration <= timedelta(days=30):
            raise RoleLifecycleError("Temporary role duration must be between 1 minute and 30 days.")
        await self._serialize_temporary_role_assignment(guild_id, user_id, role_id)
        expiry = datetime.now(UTC) + duration
        values = {
            "guild_id": guild_id, "user_id": user_id, "role_id": role_id,
            "granted_by": actor_id, "expires_at": expiry,
        }
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            raise RoleLifecycleError("Database dialect information is unavailable for temporary role persistence.")
        dialect = get_bind().dialect.name
        if dialect in {"postgresql", "sqlite"}:
            insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
            statement = insert_statement(TemporaryDiscordRole).values(**values).on_conflict_do_update(
                index_elements=[
                    TemporaryDiscordRole.guild_id,
                    TemporaryDiscordRole.user_id,
                    TemporaryDiscordRole.role_id,
                ],
                set_={"granted_by": actor_id, "expires_at": expiry},
            ).returning(TemporaryDiscordRole.id)
            record_id = await self.session.scalar(statement)
            item = await self.session.get(TemporaryDiscordRole, record_id) if record_id is not None else None
            if item is not None:
                await self.session.refresh(item)
        else:
            item = await self.session.scalar(select(TemporaryDiscordRole).where(
                TemporaryDiscordRole.guild_id == guild_id,
                TemporaryDiscordRole.user_id == user_id,
                TemporaryDiscordRole.role_id == role_id,
            ).with_for_update())
            if item is None:
                item = TemporaryDiscordRole(**values)
                self.session.add(item)
            else:
                item.granted_by, item.expires_at = actor_id, expiry
        if item is None:
            raise RoleLifecycleError("Could not persist the temporary role assignment.")
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="temporary_role_granted", actor_id=actor_id,
            target_id=user_id, resource_type="discord_role", resource_id=role_id,
            details={"expires_at": expiry.isoformat()},
        ))
        await self.session.commit()
        return item

    async def due_temporary_roles(
        self,
        now: datetime | None = None,
        *,
        after: tuple[datetime, int] | None = None,
        limit: int = 100,
    ) -> list[TemporaryDiscordRole]:
        """Return a stable keyset page of due records without starving later rows."""
        if type(limit) is not int or not 1 <= limit <= 500:
            raise RoleLifecycleError("Temporary role expiry page size must be an integer between 1 and 500.")
        cutoff = now or datetime.now(UTC)
        if not isinstance(cutoff, datetime) or cutoff.utcoffset() is None:
            raise RoleLifecycleError("Temporary role expiry cutoff must be timezone-aware.")
        statement = select(TemporaryDiscordRole).where(
            TemporaryDiscordRole.expires_at <= cutoff
        )
        if after is not None:
            if (
                not isinstance(after, tuple) or len(after) != 2
                or not isinstance(after[0], datetime) or after[0].utcoffset() is None
                or type(after[1]) is not int or not 1 <= after[1] <= 2_147_483_647
            ):
                raise RoleLifecycleError("Temporary role expiry cursor must contain an aware timestamp and positive record ID.")
            last_expiry, last_id = after
            statement = statement.where(
                (TemporaryDiscordRole.expires_at > last_expiry)
                | (
                    (TemporaryDiscordRole.expires_at == last_expiry)
                    & (TemporaryDiscordRole.id > last_id)
                )
            )
        result = await self.session.scalars(
            statement.order_by(
                TemporaryDiscordRole.expires_at, TemporaryDiscordRole.id
            ).limit(limit)
        )
        return list(result.all())

    async def lock_due_temporary_role(
        self, record_id: int, now: datetime | None = None,
    ) -> TemporaryDiscordRole | None:
        """Lock and re-check one expiry row before its Discord role is removed."""
        record_id = self._validate_id(record_id, "Temporary role record ID", maximum=2_147_483_647)
        cutoff = now or datetime.now(UTC)
        if not isinstance(cutoff, datetime) or cutoff.utcoffset() is None:
            raise RoleLifecycleError("Temporary role expiry cutoff must be timezone-aware.")
        candidate = await self.session.get(TemporaryDiscordRole, record_id)
        if candidate is None:
            return None
        await self._serialize_temporary_role_assignment(
            candidate.guild_id, candidate.user_id, candidate.role_id,
        )
        return await self.session.scalar(
            select(TemporaryDiscordRole)
            .where(
                TemporaryDiscordRole.id == record_id,
                TemporaryDiscordRole.expires_at <= cutoff,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def delete_temporary_role_record(
        self, record_id: int, *, expected_expires_at: datetime | None = None,
    ) -> bool:
        """Delete only the expiry version observed before taking the assignment lock."""
        record_id = self._validate_id(record_id, "Temporary role record ID", maximum=2_147_483_647)
        if expected_expires_at is not None and (
            not isinstance(expected_expires_at, datetime)
            or expected_expires_at.utcoffset() is None
        ):
            raise RoleLifecycleError("Expected expiry timestamp must be timezone-aware.")
        candidate = await self.session.get(TemporaryDiscordRole, record_id)
        if candidate is None:
            return False
        # Capture the expiry before waiting for the shared lock. If a concurrent
        # grant extends the timer while this caller waits, the re-read below
        # refuses to delete the newer record.
        candidate_expiry = (
            expected_expires_at if expected_expires_at is not None else candidate.expires_at
        )
        await self._serialize_temporary_role_assignment(
            candidate.guild_id, candidate.user_id, candidate.role_id,
        )
        try:
            item = await self.session.scalar(
                select(TemporaryDiscordRole)
                .where(
                    TemporaryDiscordRole.id == record_id,
                    TemporaryDiscordRole.expires_at == candidate_expiry,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if item is None:
                # The advisory lock is transaction-scoped; end this read-only transaction
                # on a stale version so callers that reuse the session do not retain it.
                await self.session.rollback()
                return False
            statement = delete(TemporaryDiscordRole).where(
                TemporaryDiscordRole.id == record_id,
                TemporaryDiscordRole.expires_at == candidate_expiry,
            )
            result = await self.session.execute(statement)
            if not result.rowcount:
                await self.session.rollback()
                return False
            self.session.add(AuditLogEntry(
                guild_id=item.guild_id, event_type="temporary_role_expired",
                target_id=item.user_id, resource_type="discord_role", resource_id=item.role_id,
                details={"temporary_role_record_id": record_id},
            ))
            await self.session.commit()
            return True
        except (Exception, asyncio.CancelledError):
            # Release the transaction-scoped advisory lock even if a query or
            # commit fails or the task is cancelled while the caller keeps this session open.
            await self.session.rollback()
            raise


    async def cancel_temporary_role_grant(
        self, record_id: int, *, expected_expires_at: datetime,
        previous_expires_at: datetime | None = None,
        previous_granted_by: int | None = None,
    ) -> bool:
        """Undo a definitely rejected grant without discarding an older valid timer."""
        record_id = self._validate_id(
            record_id, "Temporary role record ID", maximum=2_147_483_647,
        )
        if (
            not isinstance(expected_expires_at, datetime)
            or expected_expires_at.utcoffset() is None
        ):
            raise RoleLifecycleError("Expected expiry timestamp must be timezone-aware.")
        if previous_expires_at is not None and (
            not isinstance(previous_expires_at, datetime)
            or previous_expires_at.utcoffset() is None
        ):
            raise RoleLifecycleError("Previous expiry timestamp must be timezone-aware.")
        if (previous_expires_at is None) != (previous_granted_by is None):
            raise RoleLifecycleError("Previous temporary-role expiry and actor must be supplied together.")
        if previous_granted_by is not None:
            previous_granted_by = self._validate_id(previous_granted_by, "Previous grant actor ID")
        candidate = await self.session.get(TemporaryDiscordRole, record_id)
        if candidate is None:
            return False
        await self._serialize_temporary_role_assignment(
            candidate.guild_id, candidate.user_id, candidate.role_id,
        )
        try:
            item = await self.session.scalar(
                select(TemporaryDiscordRole).where(
                    TemporaryDiscordRole.id == record_id,
                    TemporaryDiscordRole.expires_at == expected_expires_at,
                ).with_for_update().execution_options(populate_existing=True)
            )
            if item is None:
                # The advisory lock is transaction-scoped. A stale rollback must
                # end its read-only transaction before a caller reuses this session.
                await self.session.rollback()
                return False
            failed_actor_id = item.granted_by
            if previous_expires_at is None:
                await self.session.delete(item)
            else:
                item.expires_at = previous_expires_at
                item.granted_by = previous_granted_by
            self.session.add(AuditLogEntry(
                guild_id=item.guild_id, event_type="temporary_role_grant_failed",
                actor_id=failed_actor_id, target_id=item.user_id,
                resource_type="discord_role", resource_id=item.role_id,
                details={
                    "temporary_role_record_id": record_id,
                    "previous_expiry_restored": previous_expires_at is not None,
                    "previous_expires_at": (
                        previous_expires_at.isoformat() if previous_expires_at is not None else None
                    ),
                },
            ))
            await self.session.commit()
            return True
        except asyncio.CancelledError:
            # Finish transaction cleanup before propagating cooperative cancellation.
            await self.session.rollback()
            raise
        except Exception:
            # Release the transaction-scoped advisory lock on query/audit/commit
            # failures while the caller keeps this session open.
            await self.session.rollback()
            raise

    async def get_persistent_role_settings(
        self, guild_id: int,
    ) -> GuildPersistentRoleSettings | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        return await self.session.get(GuildPersistentRoleSettings, guild_id)

    async def configure_persistent_roles(
        self, guild_id: int, actor_id: int, *, enabled: bool,
    ) -> GuildPersistentRoleSettings:
        guild_id = self._validate_id(guild_id, "Guild ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if type(enabled) is not bool:
            raise RoleLifecycleError("Persistent roles enabled must be a boolean.")
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RoleLifecycleError("Persistent roles require PostgreSQL or SQLite upsert support.")
        insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
        now = datetime.now(UTC)
        statement = insert_statement(GuildPersistentRoleSettings).values(
            guild_id=guild_id, enabled=enabled, updated_by=actor_id, updated_at=now,
        ).on_conflict_do_update(
            index_elements=[GuildPersistentRoleSettings.guild_id],
            set_={"enabled": enabled, "updated_by": actor_id, "updated_at": now},
        )
        await self.session.execute(statement)
        item = await self.session.get(GuildPersistentRoleSettings, guild_id)
        if item is None:
            raise RoleLifecycleError("Persistent role settings could not be loaded after saving.")
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="persistent_roles_enabled" if enabled else "persistent_roles_disabled",
            actor_id=actor_id, resource_type="guild", resource_id=guild_id,
            details={"enabled": enabled},
        ))
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def persistent_temporary_role_ids(self, guild_id: int, user_id: int) -> set[int]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        values = await self.session.scalars(
            select(TemporaryDiscordRole.role_id).where(
                TemporaryDiscordRole.guild_id == guild_id,
                TemporaryDiscordRole.user_id == user_id,
            )
        )
        return {int(value) for value in values.all()}

    async def persistent_excluded_role_ids(self, guild_id: int, user_id: int) -> set[int]:
        """Return temporary and quarantine roles that must never be persisted for a member."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        excluded = await self.persistent_temporary_role_ids(guild_id, user_id)

        # Exclude the currently configured quarantine role even if this member
        # no longer has an active quarantine record.
        settings = await self.session.get(GuildQuarantineSettings, guild_id)
        configured_role_id = getattr(settings, "quarantine_role_id", None)
        if type(configured_role_id) is int and configured_role_id > 0:
            excluded.add(configured_role_id)

        # A released record still identifies the role used for this member's
        # previous quarantine. It must not be restored as an ordinary role.
        historical_role_id = await self.session.scalar(
            select(QuarantineRecord.role_id).where(
                QuarantineRecord.guild_id == guild_id,
                QuarantineRecord.user_id == user_id,
            )
        )
        if type(historical_role_id) is int and historical_role_id > 0:
            excluded.add(historical_role_id)
        return excluded

    async def lock_persistent_role_restore(self, guild_id: int, user_id: int) -> bool:
        """Serialize restoration with quarantine and fail closed for active/unknown states.

        The caller must keep this transaction open until any Discord role edit
        has completed so QuarantineService cannot begin a concurrent assignment.
        """
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        bind = self.session.get_bind()
        if bind.dialect.name == "postgresql":
            lock_name = f"calypsa:quarantine-member:{guild_id}:{user_id}"
            await self.session.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
            )
        status = await self.session.scalar(
            select(QuarantineRecord.status).where(
                QuarantineRecord.guild_id == guild_id,
                QuarantineRecord.user_id == user_id,
            ).with_for_update()
        )
        # Unknown/malformed statuses are deliberately unsafe. Only a released
        # record or a recorded failed assignment permits ordinary-role restore.
        return status is None or status in {"released", "failed"}

    async def capture_persistent_member_roles(
        self, guild_id: int, user_id: int, role_ids: object, *, excluded_count: int = 0,
    ) -> PersistentDiscordRoleSnapshot | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        if not isinstance(role_ids, (list, tuple, set, frozenset)) or len(role_ids) > 250:
            raise RoleLifecycleError("Persistent role snapshot must contain at most 250 role IDs.")
        if type(excluded_count) is not int or not 0 <= excluded_count <= 250:
            raise RoleLifecycleError("Excluded role count must be an integer between 0 and 250.")
        normalized = sorted({self._validate_id(value, "Role ID") for value in role_ids})
        settings = await self.get_persistent_role_settings(guild_id)
        if settings is None or not settings.enabled:
            return None
        if not normalized:
            await self.session.execute(delete(PersistentDiscordRoleSnapshot).where(
                PersistentDiscordRoleSnapshot.guild_id == guild_id,
                PersistentDiscordRoleSnapshot.user_id == user_id,
            ))
            self.session.add(AuditLogEntry(
                guild_id=guild_id, event_type="persistent_member_roles_captured",
                target_id=user_id, resource_type="discord_member", resource_id=user_id,
                details={"role_count": 0, "excluded_count": excluded_count},
            ))
            await self.session.commit()
            return None
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RoleLifecycleError("Persistent role snapshots require PostgreSQL or SQLite upsert support.")
        insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
        now = datetime.now(UTC)
        statement = insert_statement(PersistentDiscordRoleSnapshot).values(
            guild_id=guild_id, user_id=user_id, role_ids=normalized,
            captured_at=now, restored_at=None,
        ).on_conflict_do_update(
            index_elements=[
                PersistentDiscordRoleSnapshot.guild_id,
                PersistentDiscordRoleSnapshot.user_id,
            ],
            set_={"role_ids": normalized, "captured_at": now, "restored_at": None},
        )
        await self.session.execute(statement)
        item = await self.session.scalar(
            select(PersistentDiscordRoleSnapshot).where(
                PersistentDiscordRoleSnapshot.guild_id == guild_id,
                PersistentDiscordRoleSnapshot.user_id == user_id,
            ).execution_options(populate_existing=True)
        )
        if item is None:
            raise RoleLifecycleError("Persistent role snapshot could not be loaded after saving.")
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="persistent_member_roles_captured",
            target_id=user_id, resource_type="discord_member", resource_id=user_id,
            details={
                "role_count": len(normalized), "role_ids": normalized,
                "excluded_count": excluded_count,
            },
        ))
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def get_persistent_member_roles(
        self, guild_id: int, user_id: int,
    ) -> PersistentDiscordRoleSnapshot | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        return await self.session.scalar(
            select(PersistentDiscordRoleSnapshot).where(
                PersistentDiscordRoleSnapshot.guild_id == guild_id,
                PersistentDiscordRoleSnapshot.user_id == user_id,
            )
        )

    async def mark_persistent_member_roles_restored(
        self, guild_id: int, user_id: int, *,
        restored_role_ids: object, skipped_role_ids: object = (),
    ) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        if not isinstance(restored_role_ids, (list, tuple, set, frozenset)):
            raise RoleLifecycleError("Restored role IDs must be a collection.")
        if not isinstance(skipped_role_ids, (list, tuple, set, frozenset)):
            raise RoleLifecycleError("Skipped role IDs must be a collection.")
        restored = sorted({self._validate_id(v, "Restored role ID") for v in restored_role_ids})
        skipped = sorted({self._validate_id(v, "Skipped role ID") for v in skipped_role_ids})
        if len(restored) > 250 or len(skipped) > 250:
            raise RoleLifecycleError("Persistent role restore result cannot exceed 250 role IDs.")
        item = await self.get_persistent_member_roles(guild_id, user_id)
        if item is None:
            return False
        item.restored_at = datetime.now(UTC)
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="persistent_member_roles_restored",
            target_id=user_id, resource_type="discord_member", resource_id=user_id,
            details={"restored_role_ids": restored, "skipped_role_ids": skipped},
        ))
        await self.session.commit()
        return True

    async def clear_persistent_member_roles(
        self, guild_id: int, user_id: int, actor_id: int,
    ) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        item = await self.get_persistent_member_roles(guild_id, user_id)
        if item is None:
            return False
        await self.session.execute(delete(PersistentDiscordRoleSnapshot).where(
            PersistentDiscordRoleSnapshot.guild_id == guild_id,
            PersistentDiscordRoleSnapshot.user_id == user_id,
        ))
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="persistent_member_roles_cleared",
            actor_id=actor_id, target_id=user_id, resource_type="discord_member",
            resource_id=user_id, details={"role_count": len(item.role_ids)},
        ))
        await self.session.commit()
        return True

    async def persistent_role_snapshot_count(self, guild_id: int) -> int:
        guild_id = self._validate_id(guild_id, "Guild ID")
        count = await self.session.scalar(
            select(func.count(PersistentDiscordRoleSnapshot.id)).where(
                PersistentDiscordRoleSnapshot.guild_id == guild_id,
            )
        )
        return int(count or 0)
