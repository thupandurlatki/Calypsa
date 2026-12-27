"""Persistent Discord role lifecycle services."""
from __future__ import annotations
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import AuditLogEntry, GuildAutoRole, PersistedDiscordRole, ReactionRole, TemporaryDiscordRole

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
        values = {
            "guild_id": guild_id, "user_id": user_id, "role_id": role_id, "created_by": actor_id,
        }
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            raise RoleLifecycleError("Database dialect information is unavailable for persistent role persistence.")
        dialect = get_bind().dialect.name
        created = False
        if dialect in {"postgresql", "sqlite"}:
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
        else:
            item = await self.session.scalar(select(PersistedDiscordRole).where(
                PersistedDiscordRole.guild_id == guild_id,
                PersistedDiscordRole.user_id == user_id,
                PersistedDiscordRole.role_id == role_id,
            ).with_for_update())
            if item is None:
                item = PersistedDiscordRole(**values)
                self.session.add(item)
                created = True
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

    async def grant_temporary_role(self, guild_id: int, user_id: int, role_id: int,
                                   actor_id: int, duration: timedelta) -> TemporaryDiscordRole:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
        role_id = self._validate_id(role_id, "Role ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if not isinstance(duration, timedelta) or not timedelta(minutes=1) <= duration <= timedelta(days=30):
            raise RoleLifecycleError("Temporary role duration must be between 1 minute and 30 days.")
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
        return await self.session.scalar(
            select(TemporaryDiscordRole)
            .where(
                TemporaryDiscordRole.id == record_id,
                TemporaryDiscordRole.expires_at <= cutoff,
            )
            .with_for_update()
        )

    async def delete_temporary_role_record(
        self, record_id: int, *, expected_expires_at: datetime | None = None,
    ) -> bool:
        record_id = self._validate_id(record_id, "Temporary role record ID", maximum=2_147_483_647)
        if expected_expires_at is not None and (
            not isinstance(expected_expires_at, datetime)
            or expected_expires_at.utcoffset() is None
        ):
            raise RoleLifecycleError("Expected expiry timestamp must be timezone-aware.")
        item = await self.session.get(TemporaryDiscordRole, record_id)
        if item is None:
            return False
        statement = delete(TemporaryDiscordRole).where(TemporaryDiscordRole.id == record_id)
        if expected_expires_at is not None:
            statement = statement.where(TemporaryDiscordRole.expires_at == expected_expires_at)
        result = await self.session.execute(statement)
        if not result.rowcount:
            return False
        self.session.add(AuditLogEntry(
            guild_id=item.guild_id, event_type="temporary_role_expired",
            target_id=item.user_id, resource_type="discord_role", resource_id=item.role_id,
            details={"temporary_role_record_id": record_id},
        ))
        await self.session.commit()
        return True
