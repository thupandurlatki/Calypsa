from datetime import UTC, datetime

import pytest
from calypsa.models import GuildAutoRole, PersistedDiscordRole, ReactionRole, TemporaryDiscordRole
from calypsa.role_lifecycle import RoleLifecycleService, RoleLifecycleError

def test_role_lifecycle_models_are_registered():
    assert "guild_auto_roles" in GuildAutoRole.metadata.tables
    assert "reaction_roles" in ReactionRole.metadata.tables
    assert "temporary_discord_roles" in TemporaryDiscordRole.metadata.tables
    assert "persisted_discord_roles" in PersistedDiscordRole.metadata.tables

def test_role_lifecycle_service_exposes_core_operations():
    assert callable(RoleLifecycleService.set_autorole)
    assert callable(RoleLifecycleService.add_reaction_role)
    assert callable(RoleLifecycleService.grant_temporary_role)
    assert callable(RoleLifecycleService.add_persisted_role)
    assert callable(RoleLifecycleService.remove_persisted_role)
    assert callable(RoleLifecycleService.list_persisted_roles)
    assert callable(RoleLifecycleService.due_temporary_roles)
    assert issubclass(RoleLifecycleError, ValueError)


def test_persisted_role_service_rejects_invalid_identifiers_and_limits():
    service = object.__new__(RoleLifecycleService)
    with pytest.raises(RoleLifecycleError):
        service._validate_id(False, "Member ID")
    with pytest.raises(RoleLifecycleError):
        service._validate_id(0, "Role ID")


@pytest.mark.asyncio
async def test_persisted_roles_round_trip_and_audit_without_duplicate_rows():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            first = await service.add_persisted_role(950, 5001, 8001, 9001)
            duplicate = await service.add_persisted_role(950, 5001, 8001, 9001)
            assert duplicate.id == first.id
            assert len(await service.list_persisted_roles(950, 5001)) == 1
            assert await service.remove_persisted_role(950, 5001, 8001, 9001)
            assert not await service.list_persisted_roles(950, 5001)
            events = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 950,
                    AuditLogEntry.event_type.in_({"persisted_role_configured", "persisted_role_removed"}),
                ).order_by(AuditLogEntry.id)
            )).all())
            assert [event.event_type for event in events] == [
                "persisted_role_configured", "persisted_role_removed",
            ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_role_lifecycle_actions_are_correlated_to_discord_role_audit_history():
    from datetime import UTC, datetime, timedelta
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            await service.set_autorole(950, 8001, 9001)
            await service.add_reaction_role(950, 7001, 6001, "🔥", 8001, 9001)
            temporary = await service.grant_temporary_role(
                950, 5001, 8001, 9001, timedelta(hours=1),
            )
            assert await service.remove_reaction_role(950, 6001, "🔥", 9001)
            assert await service.clear_autorole(950, 9001)
            due = await service.due_temporary_roles(datetime.now(UTC) + timedelta(hours=2))
            assert any(item.id == temporary.id for item in due)
            await service.delete_temporary_role_record(temporary.id)
            entries = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 950,
                    AuditLogEntry.resource_type == "discord_role",
                    AuditLogEntry.resource_id == 8001,
                ).order_by(AuditLogEntry.id)
            )).all())
            assert [entry.event_type for entry in entries] == [
                "role_autorole_configured", "reaction_role_configured",
                "temporary_role_granted", "reaction_role_removed",
                "role_autorole_cleared", "temporary_role_expired",
            ]
            assert all(entry.guild_id == 950 for entry in entries)
            assert entries[0].actor_id == 9001
            assert entries[-1].actor_id is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lock_due_temporary_role_rechecks_expiry_under_row_lock():
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base, TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            record = TemporaryDiscordRole(
                guild_id=951, user_id=5002, role_id=8002, granted_by=9002,
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            session.add(record)
            await session.commit()
            service = RoleLifecycleService(session)
            locked = await service.lock_due_temporary_role(record.id)
            assert locked is not None and locked.id == record.id
            record.expires_at = datetime.now(UTC) + timedelta(minutes=30)
            await session.commit()
            assert await service.lock_due_temporary_role(record.id) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_temporary_role_cleanup_does_not_delete_a_concurrent_extension():
    from datetime import UTC, timedelta
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, Base, TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            original = await service.grant_temporary_role(
                952, 5003, 8003, 9003, timedelta(minutes=5),
            )
            record_id = original.id
            original_expiry = original.expires_at
            # SQLite's DateTime type discards timezone metadata on round-trip.
            if original_expiry.utcoffset() is None:
                original_expiry = original_expiry.replace(tzinfo=UTC)
            await service.grant_temporary_role(
                952, 5003, 8003, 9004, timedelta(minutes=30),
            )
        async with sessions() as session:
            extended = await session.get(TemporaryDiscordRole, record_id)
            assert extended is not None
            extended_expiry = extended.expires_at
            # SQLite drops timezone metadata from both persisted timestamps.
            if extended_expiry.utcoffset() is None:
                extended_expiry = extended_expiry.replace(tzinfo=UTC)
            assert extended_expiry > original_expiry
            service = RoleLifecycleService(session)
            deleted = await service.delete_temporary_role_record(
                record_id, expected_expires_at=original_expiry,
            )
            assert deleted is False
            stored = await session.get(TemporaryDiscordRole, record_id)
            assert stored is not None and stored.expires_at == extended.expires_at
            audit = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "temporary_role_expired",
                AuditLogEntry.guild_id == 952,
            ))).all())
            assert audit == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_due_temporary_roles_keyset_pages_do_not_skip_equal_expiries():
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        expiry = datetime.now(UTC) - timedelta(minutes=5)
        async with sessions() as session:
            session.add_all([
                TemporaryDiscordRole(
                    guild_id=960, user_id=10_000 + index, role_id=8_000,
                    granted_by=9_000, expires_at=expiry,
                )
                for index in range(205)
            ])
            await session.commit()
        async with sessions() as session:
            service = RoleLifecycleService(session)
            cursor = None
            collected = []
            while True:
                page = await service.due_temporary_roles(
                    now=expiry + timedelta(seconds=1), after=cursor, limit=100,
                )
                if not page:
                    break
                collected.extend(item.id for item in page)
                last = page[-1]
                # SQLite drops timezone offsets on round-trip while PostgreSQL
                # returns TIMESTAMPTZ as aware. Normalize the test cursor to UTC.
                last_expiry = last.expires_at
                if last_expiry.utcoffset() is None:
                    last_expiry = last_expiry.replace(tzinfo=UTC)
                cursor = (last_expiry, last.id)
            assert len(collected) == 205
            assert len(set(collected)) == 205
            assert collected == sorted(collected)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_due_temporary_roles_rejects_invalid_page_sizes():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            with pytest.raises(RoleLifecycleError, match="page size"):
                await RoleLifecycleService(session).due_temporary_roles(limit=0)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_due_temporary_roles_rejects_boolean_float_and_naive_expiry_inputs():
    from datetime import datetime
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalars = AsyncMock()
    service = RoleLifecycleService(session)

    for limit in (True, False, 1.5, "10", 0, 501):
        with pytest.raises(RoleLifecycleError, match="page size"):
            await service.due_temporary_roles(limit=limit)

    for cutoff in (datetime.now(), True, "2026-12-23T00:00:00Z"):
        with pytest.raises(RoleLifecycleError, match="timezone-aware"):
            await service.due_temporary_roles(now=cutoff)

    for cursor in (
        (datetime.now(), 1),
        (datetime.now().astimezone(), True),
        (datetime.now().astimezone(), 0),
        ("2026-12-23T00:00:00Z", 1),
        [datetime.now().astimezone(), 1],
    ):
        with pytest.raises(RoleLifecycleError, match="cursor"):
            await service.due_temporary_roles(after=cursor)

    session.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_role_lifecycle_service_rejects_malformed_ids_and_values_before_database_access():
    from datetime import datetime, timedelta
    from unittest.mock import AsyncMock, Mock
    from calypsa.role_lifecycle import RoleLifecycleError, RoleLifecycleService

    session = Mock()
    session.get = AsyncMock()
    session.scalar = AsyncMock()
    session.scalars = AsyncMock()
    session.execute = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()
    session.delete = AsyncMock()
    service = RoleLifecycleService(session)

    invalid_calls = [
        lambda: service.set_autorole(True, 2, 3),
        lambda: service.clear_autorole(1, actor_id=False),
        lambda: service.get_autorole("1"),
        lambda: service.add_reaction_role(1, 2, 3, None, 4, 5),
        lambda: service.add_reaction_role(1, True, 3, "✅", 4, 5),
        lambda: service.remove_reaction_role(1, 2, None),
        lambda: service.find_reaction_role(1, 2, True),
        lambda: service.grant_temporary_role(1, 2, 3, 4, 60),
        lambda: service.grant_temporary_role(1, 2, 3, 4, timedelta(seconds=30)),
        lambda: service.lock_due_temporary_role(True),
        lambda: service.lock_due_temporary_role(1, datetime.now()),
        lambda: service.delete_temporary_role_record(True),
        lambda: service.delete_temporary_role_record(1, expected_expires_at=datetime.now()),
    ]
    for operation in invalid_calls:
        with pytest.raises((RoleLifecycleError, ValueError)):
            await operation()

    session.get.assert_not_awaited()
    session.scalar.assert_not_awaited()
    session.scalars.assert_not_awaited()
    session.execute.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()
    session.delete.assert_not_awaited()



@pytest.mark.asyncio
async def test_reaction_role_lookup_resolves_panel_mode_wrapped_emojis():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                ReactionRole(
                    guild_id=970, channel_id=701, message_id=601,
                    emoji="__calypsa_reaction_multi__:🎮", role_id=801,
                ),
                ReactionRole(
                    guild_id=970, channel_id=701, message_id=601,
                    emoji="__calypsa_reaction_unique__:🚂", role_id=802,
                ),
            ])
            await session.commit()
            service = RoleLifecycleService(session)
            multi = await service.find_reaction_role(970, 601, "🎮")
            unique = await service.find_reaction_role(970, 601, "🚂")
            assert multi is not None and multi.role_id == 801
            assert multi.emoji.startswith("__calypsa_reaction_multi__:")
            assert unique is not None and unique.role_id == 802
            assert unique.emoji.startswith("__calypsa_reaction_unique__:")
            assert await service.find_reaction_role(971, 601, "🎮") is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reaction_role_panel_access_lock_uses_matching_shared_and_exclusive_postgres_keys():
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from sqlalchemy.dialects.postgresql import dialect
    from calypsa.role_lifecycle import reaction_role_panel_access_lock

    statements = []
    parameters = []
    events = []

    class FakeSession:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        @asynccontextmanager
        async def begin(self):
            events.append("begin")
            try:
                yield
            except BaseException:
                events.append("rollback")
                raise
            else:
                events.append("commit")

        async def execute(self, statement):
            compiled = statement.compile(dialect=dialect())
            statements.append(str(compiled))
            parameters.append(compiled.params)

    session = FakeSession()

    async with reaction_role_panel_access_lock(session, 123, 456, shared=True):
        assert len(statements) == 1
        assert "pg_advisory_xact_lock_shared" in statements[0]

    async with reaction_role_panel_access_lock(session, 123, 456, shared=False):
        assert len(statements) == 2
        assert "pg_advisory_xact_lock(" in statements[1]

    assert events == ["begin", "commit", "begin", "commit"]
    assert parameters[0] == parameters[1]
    assert parameters[0]["hashtextextended_1"] == (
        "calypsa:reaction-role-panel:guild:123:message:456"
    )


@pytest.mark.asyncio
async def test_reaction_role_panel_access_lock_rolls_back_on_exception_and_skips_sqlite():
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from calypsa.role_lifecycle import reaction_role_panel_access_lock

    class FakeSession:
        def __init__(self, dialect_name):
            self.dialect_name = dialect_name
            self.begin_calls = 0
            self.execute_calls = 0
            self.events = []

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect_name))

        @asynccontextmanager
        async def begin(self):
            self.begin_calls += 1
            self.events.append("begin")
            try:
                yield
            except BaseException:
                self.events.append("rollback")
                raise
            else:
                self.events.append("commit")

        async def execute(self, _statement):
            self.execute_calls += 1

    postgres_session = FakeSession("postgresql")
    with pytest.raises(RuntimeError, match="simulate handler failure"):
        async with reaction_role_panel_access_lock(
            postgres_session, 123, 456, shared=True,
        ):
            raise RuntimeError("simulate handler failure")
    assert postgres_session.execute_calls == 1
    assert postgres_session.events == ["begin", "rollback"]

    sqlite_session = FakeSession("sqlite")
    async with reaction_role_panel_access_lock(sqlite_session, 123, 456, shared=True):
        pass
    assert sqlite_session.begin_calls == 0
    assert sqlite_session.execute_calls == 0

@pytest.mark.asyncio
async def test_legacy_reaction_role_cannot_be_added_to_an_interactive_panel_message():
    from sqlalchemy import select, func
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base, ReactionRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(ReactionRole(
                guild_id=970, channel_id=701, message_id=601,
                emoji="__calypsa_reaction_unique__:🎮", role_id=801,
            ))
            await session.commit()

            service = RoleLifecycleService(session)
            with pytest.raises(RoleLifecycleError, match="already a Calypsa role panel"):
                await service.validate_legacy_reaction_target(970, 601)
            with pytest.raises(RoleLifecycleError, match="already a Calypsa role panel"):
                await service.add_reaction_role(
                    970, 701, 601, "🎮", 802, 9001,
                )

            assert await session.scalar(
                select(func.count()).select_from(ReactionRole).where(
                    ReactionRole.guild_id == 970,
                    ReactionRole.message_id == 601,
                )
            ) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ambiguous_legacy_and_panel_reaction_lookup_fails_closed():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base, ReactionRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                ReactionRole(
                    guild_id=970, channel_id=701, message_id=601,
                    emoji="🎮", role_id=801,
                ),
                ReactionRole(
                    guild_id=970, channel_id=701, message_id=601,
                    emoji="__calypsa_reaction_multi__:🎮", role_id=802,
                ),
            ])
            await session.commit()

            with pytest.raises(RoleLifecycleError, match="multiple role mappings"):
                await RoleLifecycleService(session).find_reaction_role(970, 601, "🎮")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_legacy_reaction_mapping_uses_the_same_postgres_panel_advisory_lock():
    from types import SimpleNamespace
    from sqlalchemy.dialects.postgresql import dialect

    statements = []

    class FakeSession:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, statement):
            statements.append(statement.compile(dialect=dialect()))

    service = RoleLifecycleService(FakeSession())
    await service._serialize_reaction_role_panel_configuration(123, 456)

    assert len(statements) == 1
    compiled = statements[0]
    assert "pg_advisory_xact_lock(" in str(compiled)
    assert compiled.params["hashtextextended_1"] == (
        "calypsa:reaction-role-panel:guild:123:message:456"
    )


def test_persistent_role_models_and_helpers_are_registered():
    from calypsa.models import GuildPersistentRoleSettings, PersistentDiscordRoleSnapshot
    from calypsa.role_lifecycle import safe_persistent_role_ids

    assert "guild_persistent_role_settings" in GuildPersistentRoleSettings.metadata.tables
    assert "persistent_discord_role_snapshots" in PersistentDiscordRoleSnapshot.metadata.tables
    assert callable(safe_persistent_role_ids)
    assert callable(RoleLifecycleService.configure_persistent_roles)
    assert callable(RoleLifecycleService.capture_persistent_member_roles)
    assert callable(RoleLifecycleService.clear_persistent_member_roles)


def test_safe_persistent_role_filter_excludes_privileged_managed_temporary_and_unmanageable_roles():
    import discord

    from calypsa.role_lifecycle import safe_persistent_role_ids

    class FakeRole:
        def __init__(self, role_id, position, *, permissions=None, managed=False, default=False):
            self.id = role_id
            self.position = position
            self.permissions = permissions or discord.Permissions.none()
            self.managed = managed
            self._default = default

        def is_default(self):
            return self._default

        def __ge__(self, other):
            return self.position >= other.position

    top = FakeRole(999, 10)
    roles = [
        FakeRole(1, 0, default=True),
        FakeRole(2, 1),
        FakeRole(3, 2, permissions=discord.Permissions(administrator=True)),
        FakeRole(4, 3, managed=True),
        FakeRole(5, 4),
        FakeRole(6, 10),
    ]
    assert safe_persistent_role_ids(
        roles, bot_top_role=top, excluded_role_ids={5},
    ) == [2]


@pytest.mark.asyncio
async def test_persistent_role_snapshots_upsert_restore_clear_and_audit():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import AuditLogEntry, Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            await service.configure_persistent_roles(980, 9001, enabled=True)

            first = await service.capture_persistent_member_roles(
                980, 5001, [8003, 8001, 8003],
            )
            assert first is not None
            assert first.role_ids == [8001, 8003]
            assert await service.persistent_role_snapshot_count(980) == 1

            assert await service.mark_persistent_member_roles_restored(
                980, 5001, restored_role_ids=[8001], skipped_role_ids=[8003],
            )
            restored = await service.get_persistent_member_roles(980, 5001)
            assert restored is not None and restored.restored_at is not None

            updated = await service.capture_persistent_member_roles(
                980, 5001, [8004],
            )
            assert updated is not None
            assert updated.role_ids == [8004]
            assert updated.restored_at is None
            assert await service.persistent_role_snapshot_count(980) == 1

            assert await service.clear_persistent_member_roles(980, 5001, 9001)
            assert await service.get_persistent_member_roles(980, 5001) is None
            assert await service.persistent_role_snapshot_count(980) == 0

            events = list((await session.scalars(
                select(AuditLogEntry.event_type).where(
                    AuditLogEntry.guild_id == 980,
                ).order_by(AuditLogEntry.id)
            )).all())
            assert events == [
                "persistent_roles_enabled",
                "persistent_member_roles_captured",
                "persistent_member_roles_restored",
                "persistent_member_roles_captured",
                "persistent_member_roles_cleared",
            ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_persistent_role_snapshot_capture_is_disabled_until_explicitly_enabled():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            snapshot = await service.capture_persistent_member_roles(
                981, 5002, [8001],
            )
            assert snapshot is None
            assert await service.persistent_role_snapshot_count(981) == 0
            await service.configure_persistent_roles(981, 9002, enabled=False)
            assert await service.capture_persistent_member_roles(
                981, 5002, [8001],
            ) is None
            assert await service.persistent_role_snapshot_count(981) == 0
    finally:
        await engine.dispose()




@pytest.mark.asyncio
async def test_persistent_role_restore_fails_closed_for_active_pending_unknown_and_malformed_quarantine():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base, QuarantineRecord

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                QuarantineRecord(guild_id=984, user_id=5101, role_id=8101, status="active"),
                QuarantineRecord(guild_id=984, user_id=5102, role_id=8102, status="pending"),
                QuarantineRecord(guild_id=984, user_id=5103, role_id=8103, status="unknown"),
                QuarantineRecord(guild_id=984, user_id=5104, role_id=8104, status="unexpected"),
                QuarantineRecord(guild_id=984, user_id=5105, role_id=8105, status="released"),
                QuarantineRecord(guild_id=984, user_id=5106, role_id=8106, status="failed"),
            ])
            await session.commit()
            service = RoleLifecycleService(session)
            for user_id in (5101, 5102, 5103, 5104):
                assert await service.lock_persistent_role_restore(984, user_id) is False
            assert await service.lock_persistent_role_restore(984, 5105) is True
            assert await service.lock_persistent_role_restore(984, 5106) is True
            assert await service.lock_persistent_role_restore(984, 5199) is True
            # The member ID is scoped with the guild; another guild has no row.
            assert await service.lock_persistent_role_restore(985, 5101) is True
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_persistent_excluded_roles_include_temporary_and_historical_quarantine_roles_per_member():
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import (
        Base, GuildQuarantineSettings, QuarantineRecord, TemporaryDiscordRole,
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                GuildQuarantineSettings(
                    guild_id=982, quarantine_role_id=8010,
                    min_account_age_days=7, enabled=True,
                ),
                QuarantineRecord(
                    guild_id=982, user_id=5010, role_id=8011, status="released",
                ),
                QuarantineRecord(
                    guild_id=982, user_id=5011, role_id=8012, status="released",
                ),
                TemporaryDiscordRole(
                    guild_id=982, user_id=5010, role_id=8013, granted_by=9001,
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                ),
            ])
            await session.commit()

            service = RoleLifecycleService(session)
            assert await service.persistent_excluded_role_ids(982, 5010) == {
                8010, 8011, 8013,
            }
            assert await service.persistent_excluded_role_ids(982, 5011) == {
                8010, 8012,
            }
            assert await service.persistent_excluded_role_ids(983, 5010) == set()
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_persisted_role_add_and_remove_share_a_transaction_advisory_lock():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from sqlalchemy.dialects import postgresql

    from calypsa.role_lifecycle import RoleLifecycleService

    events = []
    lock_keys = []
    expected_lock_key = "calypsa:persisted-role:guild:950:user:5001:role:8001"
    item = SimpleNamespace(id=1, guild_id=950, user_id=5001, role_id=8001)
    session = Mock()
    session.get_bind.return_value = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"),
    )

    async def execute(statement):
        events.append("lock")
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        assert "pg_advisory_xact_lock" in sql
        assert "hashtextextended" in sql
        assert expected_lock_key in compiled.params.values()
        assert 0 in compiled.params.values()
        lock_keys.append(expected_lock_key)

    async def scalar(_statement):
        events.append("query")
        return 1 if events.count("query") == 1 else item

    session.execute = AsyncMock(side_effect=execute)
    session.scalar = AsyncMock(side_effect=scalar)
    session.get = AsyncMock(return_value=item)
    session.add = Mock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    session.delete = AsyncMock()

    service = RoleLifecycleService(session)
    await service.add_persisted_role(950, 5001, 8001, 9001)
    assert await service.remove_persisted_role(950, 5001, 8001, 9001)

    assert events == ["lock", "query", "lock", "query"]
    assert lock_keys == [expected_lock_key, expected_lock_key]
    assert session.execute.await_count == 2



@pytest.mark.parametrize(
    ("status", "ambiguous"),
    [(403, False), (429, False), (408, True), (500, True), (502, True), (None, True), ("500", True)],
)
def test_discord_role_outcome_classification_preserves_expiry_only_for_ambiguous_results(
    status, ambiguous,
):
    from types import SimpleNamespace
    from calypsa.role_lifecycle import discord_role_outcome_is_ambiguous

    assert discord_role_outcome_is_ambiguous(SimpleNamespace(status=status)) is ambiguous



@pytest.mark.asyncio
@pytest.mark.parametrize("has_previous", [False, True])
async def test_definite_temporary_role_grant_rejection_restores_previous_timer_without_losing_expiry(
    has_previous,
):
    from datetime import UTC, timedelta
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, Base, TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            previous = None
            if has_previous:
                previous = await service.grant_temporary_role(
                    990, 5990, 8990, 9989, timedelta(minutes=10),
                )
                previous_expiry = previous.expires_at
                if previous_expiry.utcoffset() is None:
                    previous_expiry = previous_expiry.replace(tzinfo=UTC)
                previous_actor = previous.granted_by
            else:
                previous_expiry = previous_actor = None

            prior_expiry, prior_actor = await service.prepare_temporary_role_grant(
                990, 5990, 8990,
            )
            if prior_expiry is not None and prior_expiry.utcoffset() is None:
                prior_expiry = prior_expiry.replace(tzinfo=UTC)
            assert prior_expiry == previous_expiry
            assert prior_actor == previous_actor
            record = await service.grant_temporary_role(
                990, 5990, 8990, 9990, timedelta(minutes=5),
            )
            failed_expiry = record.expires_at
            if failed_expiry.utcoffset() is None:
                failed_expiry = failed_expiry.replace(tzinfo=UTC)

        async with sessions() as session:
            service = RoleLifecycleService(session)
            assert await service.cancel_temporary_role_grant(
                record.id, expected_expires_at=failed_expiry,
                previous_expires_at=previous_expiry,
                previous_granted_by=previous_actor,
            )
            stored = await session.get(TemporaryDiscordRole, record.id)
            if has_previous:
                assert stored is not None
                stored_expiry = stored.expires_at
                if stored_expiry.utcoffset() is None:
                    stored_expiry = stored_expiry.replace(tzinfo=UTC)
                assert stored_expiry == previous_expiry
                assert stored.granted_by == previous_actor
            else:
                assert stored is None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 990,
            ).order_by(AuditLogEntry.id))).all())
            assert events[-1].event_type == "temporary_role_grant_failed"
            assert events[-1].actor_id == 9990
            assert events[-1].target_id == 5990
            assert events[-1].details["previous_expiry_restored"] is has_previous
    finally:
        await engine.dispose()



@pytest.mark.parametrize(
    ("already_has_role", "existing_expiry", "expected"),
    [
        (False, None, True),
        (True, None, False),
        (True, datetime.now(UTC), True),
        (False, datetime.now(UTC), True),
    ],
)
def test_temporary_role_grant_does_not_expire_a_preexisting_permanent_role(
    already_has_role, existing_expiry, expected,
):
    from calypsa.role_lifecycle import temporary_role_grant_is_safe

    assert temporary_role_grant_is_safe(
        already_has_role=already_has_role,
        existing_expiry=existing_expiry,
    ) is expected


@pytest.mark.asyncio
async def test_delete_temporary_role_record_does_not_remove_timer_extended_before_lock(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, Base, TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = RoleLifecycleService(session)
            original = await service.grant_temporary_role(
                953, 5004, 8004, 9004, timedelta(minutes=5),
            )
            record_id = original.id
            original_expiry = original.expires_at
            # SQLite drops timezone metadata from DateTime values on round-trip.
            if original_expiry.utcoffset() is None:
                original_expiry = original_expiry.replace(tzinfo=UTC)

            async def concurrent_extension_wins_before_lock(guild_id, user_id, role_id):
                stored = await session.get(TemporaryDiscordRole, record_id)
                assert stored is not None
                stored.expires_at = datetime.now(UTC) + timedelta(minutes=45)
                await session.commit()

            monkeypatch.setattr(
                service, "_serialize_temporary_role_assignment",
                concurrent_extension_wins_before_lock,
            )
            deleted = await service.delete_temporary_role_record(record_id)
            assert deleted is False

            stored = await session.scalar(
                select(TemporaryDiscordRole).where(TemporaryDiscordRole.id == record_id)
            )
            assert stored is not None
            stored_expiry = stored.expires_at
            if stored_expiry.utcoffset() is None:
                stored_expiry = stored_expiry.replace(tzinfo=UTC)
            assert stored_expiry > original_expiry
            expired_events = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.event_type == "temporary_role_expired",
                    AuditLogEntry.guild_id == 953,
                )
            )).all())
            assert expired_events == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_temporary_role_delete_rolls_back_after_locked_query_failure():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.get = AsyncMock(return_value=SimpleNamespace(
        guild_id=954,
        user_id=5005,
        role_id=8005,
        expires_at=datetime.now(UTC),
    ))
    session.scalar = AsyncMock(side_effect=RuntimeError("simulated locked re-read failure"))
    session.rollback = AsyncMock()
    service = RoleLifecycleService(session)
    service._serialize_temporary_role_assignment = AsyncMock()

    with pytest.raises(RuntimeError, match="simulated locked re-read failure"):
        await service.delete_temporary_role_record(1)

    service._serialize_temporary_role_assignment.assert_awaited_once_with(954, 5005, 8005)
    session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_temporary_role_delete_rolls_back_when_cancelled_after_lock_acquisition():
    import asyncio
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.get = AsyncMock(return_value=SimpleNamespace(
        guild_id=955,
        user_id=5006,
        role_id=8006,
        expires_at=datetime.now(UTC),
    ))
    session.scalar = AsyncMock(side_effect=asyncio.CancelledError())
    session.rollback = AsyncMock()
    service = RoleLifecycleService(session)
    service._serialize_temporary_role_assignment = AsyncMock()

    with pytest.raises(asyncio.CancelledError):
        await service.delete_temporary_role_record(2)

    service._serialize_temporary_role_assignment.assert_awaited_once_with(955, 5006, 8006)
    session.rollback.assert_awaited_once()



@pytest.mark.asyncio
async def test_cancel_temporary_role_grant_rolls_back_stale_expiry_after_lock():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.get = AsyncMock(return_value=SimpleNamespace(
        guild_id=951, user_id=5002, role_id=8002,
    ))
    session.scalar = AsyncMock(return_value=None)
    session.rollback = AsyncMock()
    session.commit = AsyncMock()
    service = RoleLifecycleService(session)
    service._serialize_temporary_role_assignment = AsyncMock()

    result = await service.cancel_temporary_role_grant(
        17, expected_expires_at=datetime.now(UTC),
    )

    assert result is False
    service._serialize_temporary_role_assignment.assert_awaited_once_with(951, 5002, 8002)
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError("database query failed"), __import__("asyncio").CancelledError()])
async def test_cancel_temporary_role_grant_rolls_back_on_query_failure_or_cancellation(failure):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.get = AsyncMock(return_value=SimpleNamespace(
        guild_id=951, user_id=5002, role_id=8002,
    ))
    session.scalar = AsyncMock(side_effect=failure)
    session.rollback = AsyncMock()
    session.commit = AsyncMock()
    service = RoleLifecycleService(session)
    service._serialize_temporary_role_assignment = AsyncMock()

    with pytest.raises(type(failure)):
        await service.cancel_temporary_role_grant(
            17, expected_expires_at=datetime.now(UTC),
        )

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
