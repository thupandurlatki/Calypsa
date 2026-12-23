import pytest

from calypsa.backups import canonical_json, payload_checksum, preview_state_fingerprint

def test_backup_checksum_is_stable_for_key_order():
    left = {"schema_version": 1, "tables": {"a": [{"x": 1, "y": 2}]}}
    right = {"tables": {"a": [{"y": 2, "x": 1}]}, "schema_version": 1}
    assert canonical_json(left) == canonical_json(right)
    assert payload_checksum(left) == payload_checksum(right)

def test_backup_checksum_detects_payload_changes():
    original = {"schema_version": 1, "tables": {"guild_settings": []}}
    changed = {"schema_version": 1, "tables": {"guild_settings": [{"is_enabled": False}]}}
    assert payload_checksum(original) != payload_checksum(changed)

from calypsa.backups import classify_backup_row


def test_preview_marks_exact_single_match_unchanged():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    assert classify_backup_row(saved, [saved.copy()], (("id",), ("guild_id", "name"))) == "unchanged"


def test_preview_marks_partial_unique_collision_as_conflict():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    current = {"id": 2, "guild_id": 10, "name": "Admin"}
    assert classify_backup_row(saved, [current], (("id",), ("guild_id", "name"))) == "conflict"


def test_preview_marks_multiple_matching_records_as_conflict():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    other = {"id": 1, "guild_id": 10, "name": "Moderator"}
    assert classify_backup_row(saved, [saved.copy(), other], (("id",), ("guild_id", "name"))) == "conflict"


def test_preview_marks_nonmatching_record_as_additive():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    current = {"id": 2, "guild_id": 10, "name": "Moderator"}
    assert classify_backup_row(saved, [current], (("id",), ("guild_id", "name"))) == "would_add"


def test_restore_preview_fingerprint_detects_value_changes_with_same_row_count():
    original = {"guild_settings": [{"guild_id": 10, "prefix": ";"}]}
    changed = {"guild_settings": [{"guild_id": 10, "prefix": "!"}]}
    first = preview_state_fingerprint("backup-1", "a" * 64, 10, original)
    second = preview_state_fingerprint("backup-1", "a" * 64, 10, changed)
    assert first != second


def test_restore_preview_fingerprint_is_stable_for_row_order():
    first = {"roles": [{"id": 2, "name": "B"}, {"id": 1, "name": "A"}]}
    reordered = {"roles": [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]}
    assert preview_state_fingerprint("backup-1", "b" * 64, 10, first) == preview_state_fingerprint(
        "backup-1", "b" * 64, 10, reordered
    )


def test_restore_preview_fingerprint_is_bound_to_guild_and_backup():
    state = {"roles": [{"id": 1, "name": "A"}]}
    baseline = preview_state_fingerprint("backup-1", "c" * 64, 10, state)
    assert baseline != preview_state_fingerprint("backup-1", "c" * 64, 11, state)
    assert baseline != preview_state_fingerprint("backup-2", "c" * 64, 10, state)
    assert baseline != preview_state_fingerprint("backup-1", "d" * 64, 10, state)


def test_preview_treats_regenerated_surrogate_id_as_unchanged():
    saved = {"id": 100, "guild_id": 10, "name": "Admin", "priority": 5}
    current = {"id": 900, "guild_id": 10, "name": "Admin", "priority": 5}
    assert classify_backup_row(
        saved, [current], (("id",), ("guild_id", "name")), frozenset({"id"})
    ) == "unchanged"


def test_preview_still_detects_changed_values_with_regenerated_id():
    saved = {"id": 100, "guild_id": 10, "name": "Admin", "priority": 5}
    current = {"id": 900, "guild_id": 10, "name": "Admin", "priority": 6}
    assert classify_backup_row(
        saved, [current], (("id",), ("guild_id", "name")), frozenset({"id"})
    ) == "conflict"


@pytest.mark.asyncio
async def test_backup_creation_rejects_oversized_payload(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa import backups
    from calypsa.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        monkeypatch.setattr(backups, "MAX_BACKUP_PAYLOAD_BYTES", 1)
        async with sessions.begin() as session:
            with pytest.raises(backups.BackupError, match="payload is too large"):
                await backups.BackupService(session).create(8301, 9301)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_backup_retention_keeps_only_newest_per_guild():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.backups import BackupService, MAX_BACKUPS_PER_GUILD
    from calypsa.models import Base, GuildBackup

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        async with sessions.begin() as session:
            service = BackupService(session)
            created_ids = []
            for _ in range(MAX_BACKUPS_PER_GUILD + 3):
                created_ids.append((await service.create(8302, 9302)).backup_id)
            retained = list((await session.scalars(
                select(GuildBackup).where(GuildBackup.guild_id == 8302)
                .order_by(GuildBackup.id.asc())
            )).all())
            assert len(retained) == MAX_BACKUPS_PER_GUILD
            assert [item.backup_id for item in retained] == created_ids[-MAX_BACKUPS_PER_GUILD:]
            # Retention is strictly guild-scoped.
            other = await service.create(8303, 9303)
            assert await session.scalar(
                select(GuildBackup.id).where(
                    GuildBackup.guild_id == 8303, GuildBackup.backup_id == other.backup_id
                )
            ) is not None
    finally:
        await engine.dispose()


from calypsa.backups import BackupError, BackupService


class _NoDatabaseAccess:
    def __getattr__(self, name):
        raise AssertionError(f"Unexpected database access through {name}.")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "args"),
    [
        ("create", (True, 9301)),
        ("create", (8301, 0)),
        ("list", (0,)),
        ("list", (8301, True)),
        ("get", (8301, "not-a-uuid")),
        ("verify", (8301, "not-a-uuid")),
        ("preview", (8301, "not-a-uuid")),
        ("restore_additive", (8301, 0, "00000000-0000-4000-8000-000000000001", "A" * 43)),
        ("create_restore_request", (8301, 0, "00000000-0000-4000-8000-000000000001")),
        ("consume_restore_request", (8301, 0, "00000000-0000-4000-8000-000000000001", "A" * 43)),
    ],
)
async def test_backup_service_rejects_invalid_ids_and_limits_before_database_access(
    method_name, args,
):
    service = BackupService(_NoDatabaseAccess())
    with pytest.raises(BackupError):
        await getattr(service, method_name)(*args)


@pytest.mark.asyncio
async def test_restore_token_and_uuid_inputs_are_validated_before_database_access():
    service = BackupService(_NoDatabaseAccess())
    for invalid_token in ("", "x" * 129, None):
        with pytest.raises(BackupError, match="Restore token must be a non-empty string"):
            await service.consume_restore_request(
                8301, 9301, "00000000-0000-4000-8000-000000000001", invalid_token
            )
    with pytest.raises(BackupError, match="canonical UUID"):
        await service.create_restore_request(8301, 9301, "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA")


@pytest.mark.asyncio
async def test_backup_cleanup_rejects_boolean_limits_and_naive_timestamps_before_database_access():
    from datetime import datetime

    service = BackupService(_NoDatabaseAccess())
    for kwargs in (
        {"batch_size": True},
        {"consumed_retention_days": False},
        {"now": datetime(2026, 1, 1)},
    ):
        with pytest.raises(BackupError):
            await service.cleanup_expired_restore_requests(**kwargs)


@pytest.mark.asyncio
async def test_backup_verify_reports_non_object_payload_without_raising(monkeypatch):
    from types import SimpleNamespace

    item = SimpleNamespace(schema_version=1, payload=[], checksum="unused")

    async def fake_get(self, guild_id, backup_id):
        return item

    monkeypatch.setattr(BackupService, "get", fake_get)
    result_item, valid, message = await BackupService(_NoDatabaseAccess()).verify(
        8301, "00000000-0000-4000-8000-000000000001"
    )
    assert result_item is item
    assert valid is False
    assert message == "Backup payload is invalid."
