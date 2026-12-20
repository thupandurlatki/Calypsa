from __future__ import annotations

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
        "category_id": 3000, "overwrites": [], "nsfw": False,
        "slowmode_delay": 5,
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
