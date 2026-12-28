from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, Base, GuildStructureSnapshot
from calypsa.structure_recovery import (
    StructureSnapshotService,
    serialize_deleted_channel,
    serialize_deleted_role,
)


def test_channel_snapshot_serialization_is_metadata_only_and_type_bounded():
    guild = SimpleNamespace(id=1000)
    channel = SimpleNamespace(
        id=2000, guild=guild, type=SimpleNamespace(name="text"), name="rules",
        position=3, category_id=3000, overwrites={}, nsfw=False, slowmode_delay=5,
        topic="This topic must not be stored.",
    )
    payload = serialize_deleted_channel(channel)
    assert payload == {
        "name": "rules", "type": "text", "position": 3,
        "category_id": 3000, "overwrites": [], "member_overwrites_omitted": 0,
        "topic_omitted": True, "nsfw": False, "slowmode_delay": 5,
    }
    assert "topic" not in payload
    unsupported = SimpleNamespace(type=SimpleNamespace(name="stage_voice"))
    assert serialize_deleted_channel(unsupported) is None


def test_managed_and_default_roles_are_not_snapshot_candidates():
    base = {
        "is_default": lambda: False, "managed": False, "name": "Moderator",
        "permissions": SimpleNamespace(value=8), "colour": SimpleNamespace(value=123),
        "hoist": True, "mentionable": False, "position": 4,
    }
    assert serialize_deleted_role(SimpleNamespace(**base)) == {
        "name": "Moderator", "permissions": 8, "colour": 123,
        "hoist": True, "mentionable": False, "position": 4,
    }
    managed = dict(base, managed=True)
    assert serialize_deleted_role(SimpleNamespace(**managed)) is None
    default = dict(base, is_default=lambda: True)
    assert serialize_deleted_role(SimpleNamespace(**default)) is None


@pytest.mark.asyncio
async def test_structure_snapshot_service_persists_role_and_channel_metadata_with_audit_links():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1001)
        channel = SimpleNamespace(
            id=2001, guild=guild, type=SimpleNamespace(name="text"), name="general",
            position=1, category_id=None, overwrites={}, nsfw=False, slowmode_delay=0,
        )
        role = SimpleNamespace(
            id=3001, guild=guild, is_default=lambda: False, managed=False,
            name="Helpers", permissions=SimpleNamespace(value=8),
            colour=SimpleNamespace(value=255), hoist=False, mentionable=True, position=2,
        )
        async with sessions() as session:
            service = StructureSnapshotService(session)
            channel_snapshot = await service.capture_channel_delete(channel, actor_id=4001)
            role_snapshot = await service.capture_role_delete(role, actor_id=4002)
            assert channel_snapshot is not None and channel_snapshot.status == "available"
            assert role_snapshot is not None and role_snapshot.status == "available"
            assert channel_snapshot.payload["name"] == "general"
            assert role_snapshot.payload["permissions"] == 8
            recent = await service.recent(guild.id)
            assert {item.structure_type for item in recent} == {"channel", "role"}
            entries = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == guild.id,
                    AuditLogEntry.event_type == "structure_snapshot_captured",
                )
            )).all())
            assert len(entries) == 2
            assert {(entry.resource_type, entry.resource_id) for entry in entries} == {
                ("discord_channel", 2001), ("discord_role", 3001),
            }
            assert {entry.actor_id for entry in entries} == {4001, 4002}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_structure_recovery_preview_and_request_are_guild_scoped_actor_bound_and_single_pending():
    import hashlib
    from datetime import datetime, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, GuildStructureRecoveryRequest
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1010, structure_type="channel", structure_id=2020,
                actor_id=3030, payload={"name": "rules", "type": "text"},
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id
        async with sessions() as session:
            service = StructureRecoveryService(session)
            preview = await service.preview(1010, snapshot_id)
            assert preview["structure_type"] == "channel"
            assert preview["structure_id"] == 2020
            with pytest.raises(StructureRecoveryError):
                await service.preview(1011, snapshot_id)
            token, expires_at = await service.create_request(1010, snapshot_id, 4040)
            assert len(token) >= 40
            assert expires_at > datetime.now(timezone.utc)
            with pytest.raises(StructureRecoveryError):
                await service.create_request(1010, snapshot_id, 4040)
            request = await session.scalar(select(GuildStructureRecoveryRequest).where(
                GuildStructureRecoveryRequest.snapshot_id == snapshot_id,
            ))
            assert request is not None
            assert request.actor_id == 4040
            assert request.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
            assert request.token_hash != token
            assert await service.cancel_request(1010, 4041, token) is False
            assert await service.cancel_request(1010, 4040, token) is True
            cancelled_snapshot = await session.get(GuildStructureSnapshot, snapshot_id)
            assert cancelled_snapshot is not None
            assert cancelled_snapshot.status == "available"
            assert cancelled_snapshot.recovery_started_at is None

            replacement_token, _ = await service.create_request(1010, snapshot_id, 4040)
            recovering_snapshot = await service.consume_request(1010, 4040, replacement_token)
            assert recovering_snapshot.status == "recovering"
            assert recovering_snapshot.recovery_started_at is not None
            with pytest.raises(StructureRecoveryError):
                await service.consume_request(1010, 4040, replacement_token)

            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 1010,
                AuditLogEntry.event_type.in_((
                    "structure_recovery_requested", "structure_recovery_request_cancelled",
                )),
            ))).all())
            assert {item.event_type for item in events} == {
                "structure_recovery_requested", "structure_recovery_request_cancelled",
            }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_structure_recovery_confirmation_is_single_use_and_finalizes_snapshot():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, GuildStructureRecoveryRequest
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1020, structure_type="channel", structure_id=2021,
                payload={"name": "rules", "type": "text"},
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id
        async with sessions() as session:
            service = StructureRecoveryService(session)
            token, _ = await service.create_request(1020, snapshot_id, 4042)
            consumed = await service.consume_request(1020, 4042, token)
            assert consumed.status == "recovering"
            assert consumed.recovery_started_at is not None
            with pytest.raises(StructureRecoveryError):
                await service.consume_request(1020, 4042, token)
            with pytest.raises(StructureRecoveryError):
                await service.create_request(1020, snapshot_id, 4042)
            recovered = await service.mark_recovered(1020, snapshot_id, 4042, 3031)
            assert recovered.status == "recovered"
            assert recovered.recovered_by == 4042
            assert recovered.recovered_at is not None
            assert recovered.recovery_started_at is None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 1020,
                AuditLogEntry.event_type.in_((
                    "structure_recovery_authorization_consumed", "structure_recovered",
                )),
            ))).all())
            assert {item.event_type for item in events} == {
                "structure_recovery_authorization_consumed", "structure_recovered",
            }
            request = await session.scalar(select(GuildStructureRecoveryRequest).where(
                GuildStructureRecoveryRequest.snapshot_id == snapshot_id,
            ))
            assert request.consumed_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_failed_structure_recovery_releases_snapshot_for_new_authorization():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.structure_recovery import StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1021, structure_type="role", structure_id=2022,
                payload={"name": "Helper", "permissions": 0},
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id
        async with sessions() as session:
            service = StructureRecoveryService(session)
            token, _ = await service.create_request(1021, snapshot_id, 4043)
            await service.consume_request(1021, 4043, token)
            await service.record_failure(1021, snapshot_id, 4043, "Discord rejected create_role")
            assert (await session.get(GuildStructureSnapshot, snapshot_id)).status == "available"
            new_token, _ = await service.create_request(1021, snapshot_id, 4043)
            assert new_token != token
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_restore_structure_snapshot_recreates_role_with_saved_permissions_and_position():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.structure_recovery import restore_structure_snapshot

    role = SimpleNamespace(id=5001, edit=AsyncMock())
    guild = SimpleNamespace(
        id=4500,
        me=SimpleNamespace(top_role=SimpleNamespace(position=20)),
        create_role=AsyncMock(return_value=role),
    )
    snapshot = SimpleNamespace(
        structure_type="role",
        payload={
            "name": "Helpers", "permissions": 8, "colour": 123,
            "hoist": True, "mentionable": False, "position": 4,
        },
    )
    restored, warnings = await restore_structure_snapshot(guild, snapshot, reason="test recovery")
    assert restored is role
    assert warnings == []
    guild.create_role.assert_awaited_once()
    assert guild.create_role.await_args.kwargs["permissions"].value == 8
    role.edit.assert_awaited_once_with(position=4, reason="test recovery")


@pytest.mark.asyncio
async def test_restore_structure_snapshot_skips_missing_channel_references_safely():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.structure_recovery import restore_structure_snapshot

    guild = SimpleNamespace(
        id=1030, default_role=object(), channels=[],
        get_channel=lambda _channel_id: None,
        get_role=lambda _role_id: None,
        create_text_channel=AsyncMock(return_value=SimpleNamespace(id=6001, mention="#restored")),
    )
    snapshot = SimpleNamespace(
        structure_type="channel",
        payload={
            "name": "rules", "type": "text", "position": 2,
            "category_id": 7001, "overwrites": [
                {"role_id": 8001, "allow": 8, "deny": 0},
            ],
            "nsfw": False, "slowmode_delay": 5,
        },
    )
    restored, warnings = await restore_structure_snapshot(guild, snapshot, reason="test recovery")
    assert restored.id == 6001
    assert len(warnings) == 2
    guild.create_text_channel.assert_awaited_once()
    kwargs = guild.create_text_channel.await_args.kwargs
    assert kwargs["category"] is None
    assert kwargs["overwrites"] == {}
    assert kwargs["slowmode_delay"] == 5


@pytest.mark.asyncio
async def test_structure_recovery_authorization_rejects_wrong_actor_guild_and_mutated_snapshot():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1022, structure_type="channel", structure_id=2023,
                payload={"name": "private-rules", "type": "text"},
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id

        async with sessions() as session:
            service = StructureRecoveryService(session)
            token, _ = await service.create_request(1022, snapshot_id, 4044)
            with pytest.raises(StructureRecoveryError):
                await service.inspect_request(1022, 4045, token)
            with pytest.raises(StructureRecoveryError):
                await service.inspect_request(1023, 4044, token)

            snapshot = await session.get(GuildStructureSnapshot, snapshot_id)
            assert snapshot is not None
            snapshot.payload = {"name": "tampered-rules", "type": "text"}
            await session.commit()

            with pytest.raises(StructureRecoveryError, match="changed after authorization"):
                await service.inspect_request(1022, 4044, token)
            assert snapshot.status == "available"
            assert snapshot.recovery_started_at is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_structure_snapshot_retention_is_guild_scoped_and_preserves_active_recoveries(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import calypsa.structure_recovery as recovery_module
    from calypsa.structure_recovery import StructureSnapshotService

    monkeypatch.setattr(recovery_module, "MAX_STRUCTURE_SNAPSHOTS_PER_GUILD", 2)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshots = [
                GuildStructureSnapshot(guild_id=1031, structure_type="channel",
                    structure_id=7000 + index, payload={"name": f"channel-{index}"},
                    status="available")
                for index in range(4)
            ]
            active = GuildStructureSnapshot(
                guild_id=1031, structure_type="role", structure_id=7999,
                payload={"name": "in-progress"}, status="recovering",
            )
            other_guild = GuildStructureSnapshot(
                guild_id=1032, structure_type="channel", structure_id=8001,
                payload={"name": "other-guild"}, status="available",
            )
            session.add_all([*snapshots, active, other_guild])
            await session.flush()
            service = StructureSnapshotService(session)
            pruned = await service._prune_snapshots(1031)
            await session.commit()

            remaining = list((await session.scalars(select(GuildStructureSnapshot).where(
                GuildStructureSnapshot.guild_id == 1031,
            ))).all())
            assert pruned == 2
            assert {item.structure_id for item in remaining} == {7002, 7003, 7999}
            assert next(item for item in remaining if item.status == "recovering").structure_id == 7999
            assert await session.scalar(select(GuildStructureSnapshot.id).where(
                GuildStructureSnapshot.guild_id == 1032,
                GuildStructureSnapshot.structure_id == 8001,
            )) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_recovery_state_reconciliation_releases_or_finalizes_stuck_snapshot():
    from datetime import datetime, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.structure_recovery import StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            release_snapshot = GuildStructureSnapshot(
                guild_id=1040, structure_type="channel", structure_id=2040,
                payload={"name": "rules", "type": "text"}, status="recovering",
                recovery_started_at=datetime.now(timezone.utc),
            )
            recovered_snapshot = GuildStructureSnapshot(
                guild_id=1040, structure_type="role", structure_id=2041,
                payload={"name": "Helpers", "permissions": 0}, status="recovering",
                recovery_started_at=datetime.now(timezone.utc),
            )
            session.add_all([release_snapshot, recovered_snapshot])
            await session.commit()
            release_id, recovered_id = release_snapshot.id, recovered_snapshot.id
        async with sessions() as session:
            service = StructureRecoveryService(session)
            released = await service.resolve_recovery_state(
                1040, release_id, 5050, resolution="release",
            )
            assert released.status == "available"
            assert released.recovery_started_at is None
            recovered = await service.resolve_recovery_state(
                1040, recovered_id, 5050, resolution="recovered", new_structure_id=3041,
            )
            assert recovered.status == "recovered"
            assert recovered.recovered_by == 5050
            assert recovered.recovered_at is not None
    finally:
        await engine.dispose()


def test_recovery_state_resolution_requires_explicit_confirmation_and_existing_resource():
    from types import SimpleNamespace
    from calypsa.structure_recovery import StructureRecoveryError, validate_recovery_resolution

    from unittest.mock import Mock

    snapshot = SimpleNamespace(
        id=55, structure_type="channel", structure_id=2055,
        payload={
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [], "nsfw": False,
            "slowmode_delay": 0, "topic_omitted": True,
            "member_overwrites_omitted": 0,
        },
    )
    guild = SimpleNamespace(
        id=100,
        get_channel=Mock(return_value=None),
        get_role=Mock(return_value=None),
        channels=[],
        roles=[],
    )
    with pytest.raises(StructureRecoveryError):
        validate_recovery_resolution(guild, snapshot, resolution="release", confirmation="wrong")
    assert validate_recovery_resolution(
        guild, snapshot, resolution="release", confirmation="RELEASE-55",
    ) is None
    guild.channels = [SimpleNamespace(name="rules", type=SimpleNamespace(name="text"))]
    with pytest.raises(StructureRecoveryError):
        validate_recovery_resolution(guild, snapshot, resolution="release", confirmation="RELEASE-55")
    guild.channels = []
    guild.get_channel = lambda channel_id: SimpleNamespace(type=SimpleNamespace(name="text"), name="rules") if channel_id == 3055 else None
    assert validate_recovery_resolution(
        guild, snapshot, resolution="recovered", new_structure_id=3055,
    ) == 3055
    with pytest.raises(StructureRecoveryError):
        validate_recovery_resolution(guild, snapshot, resolution="recovered", new_structure_id=9999)


@pytest.mark.asyncio
async def test_structure_recovery_state_reconciliation_is_audited_and_guild_scoped():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            release_snapshot = GuildStructureSnapshot(
                guild_id=1033, structure_type="channel", structure_id=9001,
                payload={"name": "announcements"}, status="recovering",
            )
            recovered_snapshot = GuildStructureSnapshot(
                guild_id=1033, structure_type="role", structure_id=9002,
                payload={"name": "Moderator"}, status="recovering",
            )
            other_guild_snapshot = GuildStructureSnapshot(
                guild_id=1034, structure_type="channel", structure_id=9003,
                payload={"name": "private"}, status="recovering",
            )
            session.add_all([release_snapshot, recovered_snapshot, other_guild_snapshot])
            await session.commit()
            release_id, recovered_id, other_id = (
                release_snapshot.id, recovered_snapshot.id, other_guild_snapshot.id,
            )

        async with sessions() as session:
            service = StructureRecoveryService(session)
            released = await service.resolve_recovery_state(
                1033, release_id, 4045, resolution="release",
            )
            assert released.status == "available"
            assert released.recovery_started_at is None
            completed = await service.resolve_recovery_state(
                1033, recovered_id, 4045, resolution="recovered",
                new_structure_id=9102,
            )
            assert completed.status == "recovered"
            assert completed.recovered_by == 4045
            assert completed.recovered_at is not None
            with pytest.raises(StructureRecoveryError):
                await service.resolve_recovery_state(
                    1033, other_id, 4045, resolution="invalid",
                )
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 1033,
                AuditLogEntry.event_type == "structure_recovery_reconciled",
            ))).all())
            assert len(events) == 2
            assert {event.details["resolution"] for event in events} == {"release", "recovered"}
            with pytest.raises(StructureRecoveryError):
                await service.get_recovering_snapshot(1033, other_id)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_recovery_request_retention_prunes_only_old_records_in_the_current_guild():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import GuildStructureRecoveryRequest
    from calypsa.structure_recovery import StructureRecoveryService

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1040, structure_type="channel", structure_id=9200,
                payload={"name": "retention-test"},
            )
            other_snapshot = GuildStructureSnapshot(
                guild_id=1041, structure_type="channel", structure_id=9201,
                payload={"name": "other-guild"},
            )
            session.add_all([snapshot, other_snapshot])
            await session.flush()
            old_expired = GuildStructureRecoveryRequest(
                request_id="old-expired", guild_id=1040, snapshot_id=snapshot.id,
                actor_id=1, token_hash="a" * 64, snapshot_checksum="b" * 64,
                preview_fingerprint="c" * 64, expires_at=now - timedelta(days=31),
            )
            old_consumed = GuildStructureRecoveryRequest(
                request_id="old-consumed", guild_id=1040, snapshot_id=snapshot.id,
                actor_id=2, token_hash="d" * 64, snapshot_checksum="e" * 64,
                preview_fingerprint="f" * 64, expires_at=now + timedelta(days=1),
                consumed_at=now - timedelta(days=31),
            )
            recent_expired = GuildStructureRecoveryRequest(
                request_id="recent-expired", guild_id=1040, snapshot_id=snapshot.id,
                actor_id=3, token_hash="1" * 64, snapshot_checksum="2" * 64,
                preview_fingerprint="3" * 64, expires_at=now - timedelta(days=1),
            )
            other_guild_old = GuildStructureRecoveryRequest(
                request_id="other-old", guild_id=1041, snapshot_id=other_snapshot.id,
                actor_id=4, token_hash="4" * 64, snapshot_checksum="5" * 64,
                preview_fingerprint="6" * 64, expires_at=now - timedelta(days=31),
            )
            session.add_all([old_expired, old_consumed, recent_expired, other_guild_old])
            await session.commit()
        async with sessions() as session:
            pruned = await StructureRecoveryService(session)._prune_recovery_requests(1040, now=now)
            await session.commit()
            remaining = list((await session.scalars(select(GuildStructureRecoveryRequest))).all())
            assert pruned == 2
            assert {item.request_id for item in remaining} == {"recent-expired", "other-old"}
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_ambiguous_structure_recovery_keeps_snapshot_locked_for_manual_reconciliation():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1301,
                structure_type="channel",
                structure_id=2302,
                payload={"name": "rules", "type": "text", "overwrites": []},
                status="recovering",
                recovery_started_at=datetime.now(UTC),
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id

        async with sessions() as session:
            service = StructureRecoveryService(session)
            await service.record_failure(
                1301, snapshot_id, 3403, "Discord HTTP 503 after create request",
                outcome_unknown=True,
            )
            stored = await session.get(GuildStructureSnapshot, snapshot_id)
            assert stored is not None
            assert stored.status == "recovering"
            assert stored.recovery_started_at is not None
            with pytest.raises(StructureRecoveryError, match="(?i)no available structure snapshot"):
                await service.create_request(1301, snapshot_id, 3403)

            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 1301,
                AuditLogEntry.event_type == "structure_recovery_outcome_unknown",
            ))
            assert event is not None
            assert event.details["outcome"] == "unknown"
    finally:
        await engine.dispose()


def test_structure_recovery_failure_classification_is_conservative():
    import asyncio
    import discord
    from calypsa.structure_recovery import recovery_outcome_is_ambiguous

    http_408 = discord.HTTPException(
        SimpleNamespace(status=408, reason="Request Timeout", headers={}),
        {"message": "request timed out"},
    )
    http_503 = discord.HTTPException(
        SimpleNamespace(status=503, reason="Service Unavailable", headers={}),
        {"message": "server error"},
    )
    http_403 = discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden", headers={}),
        {"message": "forbidden"},
    )
    assert recovery_outcome_is_ambiguous(http_408) is True
    assert recovery_outcome_is_ambiguous(http_503) is True
    assert recovery_outcome_is_ambiguous(http_403) is False
    assert recovery_outcome_is_ambiguous(asyncio.TimeoutError()) is True
    assert recovery_outcome_is_ambiguous(RuntimeError("unclassified transport failure")) is True
    assert recovery_outcome_is_ambiguous(ValueError("invalid saved payload")) is False


@pytest.mark.asyncio
async def test_structure_recovery_service_rejects_malformed_ids_tokens_and_expiry_before_database_access():
    from unittest.mock import AsyncMock, Mock
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    session = Mock()
    session.scalar = AsyncMock()
    session.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: []))
    session.execute = AsyncMock()
    session.commit = AsyncMock()
    session.get = AsyncMock()
    service = StructureRecoveryService(session)

    invalid_operations = [
        lambda: service.recent(True),
        lambda: service.recent(1000, True),
        lambda: service.preview(1000, True),
        lambda: service.create_request(1000, 2000, 3000, expires_seconds=True),
        lambda: service.create_request(1000, 2000, 3000, expires_seconds=60.0),
        lambda: service.cancel_request(1000, 3000, None),
        lambda: service.cancel_request(1000, 3000, "invalid token with spaces"),
        lambda: service.inspect_request(1000, 3000, "token\nwith-linebreak"),
        lambda: service.consume_request(1000, 3000, 3.14),
        lambda: service.mark_recovered(1000, 2000, 3000, True),
        lambda: service.get_recovering_snapshot(1000, "2000"),
        lambda: service.resolve_recovery_state(
            1000, 2000, 3000, resolution="recovered", new_structure_id=True,
        ),
        lambda: service.resolve_recovery_state(1000, 2000, 3000, resolution=1),
        lambda: service.record_failure(
            1000, 2000, 3000, "failure", outcome_unknown=1,
        ),
        lambda: service.record_failure(1000, 2000, 3000, None),
    ]

    for index, operation in enumerate(invalid_operations):
        try:
            await operation()
        except (StructureRecoveryError, ValueError):
            continue
        pytest.fail(f"Malformed recovery input at case {index} was not rejected before database access.")

    session.scalar.assert_not_awaited()
    session.scalars.assert_not_awaited()
    session.execute.assert_not_awaited()
    session.commit.assert_not_awaited()
    session.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_structure_recovery_mark_recovered_validates_warning_payload_before_database_access():
    from unittest.mock import AsyncMock, Mock
    from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

    session = Mock()
    session.scalar = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()
    service = StructureRecoveryService(session)

    invalid_warnings = [
        "warning as a string, not a list",
        [1],
        ["x" * 501],
        ["safe"] * 201,
    ]
    for warnings in invalid_warnings:
        with pytest.raises(StructureRecoveryError):
            await service.mark_recovered(
                1000, 2000, 3000, 4000, warnings=warnings,
            )

    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("structure_type", "payload"),
    [
        ("role", {
            "name": "Helpers", "permissions": True, "colour": 123,
            "hoist": True, "mentionable": False, "position": 4,
        }),
        ("role", {
            "name": "", "permissions": 0, "colour": 123,
            "hoist": True, "mentionable": False, "position": 4,
        }),
        ("role", {
            "name": "Helpers", "permissions": 0, "colour": -1,
            "hoist": True, "mentionable": False, "position": 4,
        }),
        ("role", {
            "name": "Helpers", "permissions": 0, "colour": 123,
            "hoist": 1, "mentionable": False, "position": 4,
        }),
        ("role", {
            "name": "Helpers", "permissions": 0, "colour": 123,
            "hoist": True, "mentionable": False, "position": True,
        }),
        ("channel", {
            "name": "rules", "type": "news", "position": 2,
            "category_id": None, "overwrites": [],
        }),
        ("channel", {
            "name": "rules", "type": "text", "position": 2,
            "category_id": True, "overwrites": [],
        }),
        ("channel", {
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [
                {"role_id": 3000, "allow": True, "deny": 0},
            ],
        }),
        ("channel", {
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [
                {"role_id": 3000, "allow": 0, "deny": 0},
                {"role_id": 3000, "allow": 0, "deny": 0},
            ],
        }),
        ("channel", {
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [], "nsfw": 1,
        }),
        ("channel", {
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [], "slowmode_delay": 21601,
        }),
        ("channel", {
            "name": "voice", "type": "voice", "position": 2,
            "category_id": None, "overwrites": [], "bitrate": 1,
        }),
        ("channel", {
            "name": "voice", "type": "voice", "position": 2,
            "category_id": None, "overwrites": [], "user_limit": True,
        }),
        ("channel", {
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [], "unexpected": "untrusted",
        }),
    ],
)
async def test_restore_structure_snapshot_rejects_corrupt_payload_before_discord_side_effects(
    structure_type, payload,
):
    from unittest.mock import AsyncMock, Mock
    from calypsa.structure_recovery import StructureRecoveryError, restore_structure_snapshot

    guild = SimpleNamespace(
        id=1000,
        me=SimpleNamespace(top_role=SimpleNamespace(position=20)),
        channels=[],
        default_role=object(),
        get_role=Mock(return_value=None),
        get_channel=Mock(return_value=None),
        create_role=AsyncMock(),
        create_text_channel=AsyncMock(),
        create_voice_channel=AsyncMock(),
        create_category=AsyncMock(),
    )
    snapshot = SimpleNamespace(structure_type=structure_type, payload=payload)

    with pytest.raises(StructureRecoveryError):
        await restore_structure_snapshot(guild, snapshot, reason="recovery payload test")

    guild.create_role.assert_not_awaited()
    guild.create_text_channel.assert_not_awaited()
    guild.create_voice_channel.assert_not_awaited()
    guild.create_category.assert_not_awaited()
    guild.get_role.assert_not_called()
    guild.get_channel.assert_not_called()


@pytest.mark.asyncio
async def test_structure_recovery_can_finalize_after_more_than_fifty_restore_warnings():
    from datetime import UTC, datetime
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.structure_recovery import StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=1401,
                structure_type="channel",
                structure_id=2402,
                payload={"name": "rules", "type": "text", "overwrites": []},
                status="recovering",
                recovery_started_at=datetime.now(UTC),
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id

        warnings = [f"Deleted permission role {index} was skipped." for index in range(104)]
        async with sessions() as session:
            recovered = await StructureRecoveryService(session).mark_recovered(
                1401, snapshot_id, 3403, 4404, warnings=warnings,
            )
            assert recovered.status == "recovered"
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 1401,
                AuditLogEntry.event_type == "structure_recovered",
                AuditLogEntry.target_id == 4404,
            ))
            assert event is not None
            assert len(event.details["warnings"]) == 10
            assert event.details["warnings"] == warnings[:10]
            assert event.details["warnings_omitted"] == 94
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("structure_type", "preview"),
    [
        ("channel", {"structure_id": True, "payload": {
            "name": "rules", "type": "text", "position": 1,
            "category_id": None, "overwrites": [],
        }}),
        ("channel", {"structure_id": 200, "payload": {
            "name": "rules", "type": "news", "position": 1,
            "category_id": None, "overwrites": [],
        }}),
        ("channel", {"structure_id": 200, "payload": {
            "name": "rules", "type": "text", "position": 1,
            "category_id": True, "overwrites": [],
        }}),
        ("channel", {"structure_id": 200, "payload": {
            "name": "rules", "type": "text", "position": 1,
            "category_id": None, "overwrites": [
                {"role_id": 300, "allow": True, "deny": 0},
            ],
        }}),
        ("role", {"structure_id": 200, "payload": {
            "name": "Moderator", "permissions": 0, "colour": 0,
            "hoist": 1, "mentionable": False, "position": 1,
        }}),
    ],
)
def test_recovery_preconditions_reject_malformed_preview_before_discord_lookups(
    structure_type, preview,
):
    from unittest.mock import Mock
    from calypsa.structure_recovery import StructureRecoveryError, validate_recovery_preconditions

    guild = SimpleNamespace(
        id=100,
        owner_id=101,
        me=SimpleNamespace(
            top_role=SimpleNamespace(position=50),
            guild_permissions=SimpleNamespace(manage_channels=True, manage_roles=True),
        ),
        get_channel=Mock(return_value=None),
        get_role=Mock(return_value=None),
    )
    actor = SimpleNamespace(
        id=101,
        guild=guild,
        top_role=SimpleNamespace(position=50),
        guild_permissions=SimpleNamespace(manage_channels=True, manage_roles=True),
    )
    with pytest.raises(StructureRecoveryError):
        validate_recovery_preconditions(
            guild, actor, {"structure_type": structure_type, **preview},
        )
    guild.get_channel.assert_not_called()
    guild.get_role.assert_not_called()


@pytest.mark.parametrize(
    ("resolution", "new_structure_id", "confirmation"),
    [
        (1, None, None),
        ("recovered", True, None),
        ("recovered", 3055.0, None),
        ("recovered", 2055, None),
        ("release", True, "RELEASE-55"),
        ("release", None, True),
    ],
)
def test_recovery_resolution_rejects_coercible_or_mismatched_inputs_before_lookup(
    resolution, new_structure_id, confirmation,
):
    from unittest.mock import Mock
    from calypsa.structure_recovery import StructureRecoveryError, validate_recovery_resolution

    snapshot = SimpleNamespace(
        id=55,
        structure_type="channel",
        structure_id=2055,
        payload={
            "name": "rules", "type": "text", "position": 2,
            "category_id": None, "overwrites": [], "nsfw": False,
            "slowmode_delay": 0,
        },
    )
    guild = SimpleNamespace(
        id=100,
        get_channel=Mock(return_value=None),
        get_role=Mock(return_value=None),
        channels=[],
        roles=[],
    )
    with pytest.raises(StructureRecoveryError):
        validate_recovery_resolution(
            guild, snapshot, resolution=resolution,
            new_structure_id=new_structure_id, confirmation=confirmation,
        )
    guild.get_channel.assert_not_called()
    guild.get_role.assert_not_called()
