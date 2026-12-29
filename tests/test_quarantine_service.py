from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, Base, QuarantineRecord, GuildQuarantineSettings
from calypsa.security import QuarantineError, QuarantineService


def _quarantine_fixture():
    guild = SimpleNamespace(id=100, owner_id=101)
    actor = SimpleNamespace(id=101, guild=guild)
    role = SimpleNamespace(id=102, guild=guild)
    return guild, actor, role


@pytest.mark.parametrize("min_age_days", [True, 0, -1, 366, 1.5, "30"])
@pytest.mark.asyncio
async def test_quarantine_config_rejects_non_integer_or_out_of_range_threshold_before_database(min_age_days):
    session = Mock()
    session.get = AsyncMock()
    session.add = Mock()
    guild, actor, role = _quarantine_fixture()

    with pytest.raises(QuarantineError, match="integer between 1 and 365"):
        await QuarantineService(session).configure(
            guild, actor, role, min_age_days,
        )
    session.get.assert_not_awaited()
    session.add.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("guild_id", True),
        ("actor_id", 0),
    ],
)
@pytest.mark.asyncio
async def test_quarantine_disable_rejects_invalid_ids_before_database(field, value):
    session = Mock()
    session.get = AsyncMock()
    service = QuarantineService(session)
    guild_id = value if field == "guild_id" else 100
    actor_id = value if field == "actor_id" else 101
    guild = SimpleNamespace(id=guild_id, owner_id=101)
    actor = SimpleNamespace(id=actor_id, guild=guild)

    with pytest.raises(QuarantineError):
        await service.disable(guild, actor)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_quarantine_config_rejects_actor_from_another_guild_before_database():
    session = Mock()
    session.get = AsyncMock()
    guild, actor, role = _quarantine_fixture()
    actor.guild = SimpleNamespace(id=200)

    with pytest.raises(QuarantineError, match="Actor must belong"):
        await QuarantineService(session).configure(guild, actor, role, 30)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_quarantine_join_rejects_naive_member_creation_time_before_database():
    session = Mock()
    session.get = AsyncMock()
    guild = SimpleNamespace(id=100)
    member = SimpleNamespace(
        id=101, guild=guild, created_at=datetime(2026, 12, 20),
    )

    with pytest.raises(QuarantineError, match="timezone-aware"):
        await QuarantineService(session).quarantine_if_new(member)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_quarantine_release_rejects_cross_guild_actor_or_target_before_rbac():
    session = Mock()
    session.execute = AsyncMock()
    guild = SimpleNamespace(id=100)
    actor = SimpleNamespace(id=101, guild=guild)
    target = SimpleNamespace(id=102, guild=SimpleNamespace(id=200))

    with pytest.raises(QuarantineError, match="both belong"):
        await QuarantineService(session).release(guild, actor, target)
    session.execute.assert_not_awaited()

class _Role:
    def __init__(self, role_id, guild):
        self.id = role_id
        self.guild = guild
        self.managed = False

    def is_default(self):
        return False

    def __ge__(self, other):
        return False


@pytest_asyncio.fixture
async def quarantine_sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


def _new_member_fixture(*, add_roles):
    bot_role = _Role(900, None)
    bot_member = SimpleNamespace(
        top_role=bot_role,
        guild_permissions=SimpleNamespace(manage_roles=True),
    )
    guild = SimpleNamespace(id=700, owner_id=701, me=bot_member)
    role = _Role(702, guild)
    guild.get_role = lambda role_id: role if role_id == role.id else None
    bot_role.guild = guild
    member = SimpleNamespace(
        id=703,
        guild=guild,
        bot=False,
        created_at=datetime.now(UTC) - timedelta(days=1),
        add_roles=add_roles,
        roles=[],
    )
    return guild, role, member


@pytest.mark.parametrize(
    "failure_mode,expected_reason",
    [
        ("missing_role", "role_missing_or_bot_permission"),
        ("missing_permission", "role_missing_or_bot_permission"),
        ("role_hierarchy", "role_hierarchy"),
    ],
)
@pytest.mark.asyncio
async def test_underage_member_quarantine_enforcement_failure_blocks_role_reapplication(
    monkeypatch, quarantine_sessions, failure_mode, expected_reason,
):
    add_roles = AsyncMock()
    guild, role, member = _new_member_fixture(add_roles=add_roles)
    if failure_mode == "missing_role":
        guild.get_role = lambda role_id: None
    elif failure_mode == "missing_permission":
        guild.me.guild_permissions.manage_roles = False
    else:
        monkeypatch.setattr(
            _Role, "__ge__", lambda self, other: True,
        )

    async with quarantine_sessions() as session:
        session.add(GuildQuarantineSettings(
            guild_id=guild.id, quarantine_role_id=role.id,
            min_account_age_days=30, enabled=True,
        ))
        await session.commit()

        with pytest.raises(QuarantineError, match="cannot be enforced"):
            await QuarantineService(session).quarantine_if_new(member)

        add_roles.assert_not_awaited()
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == guild.id,
            AuditLogEntry.event_type == "quarantine_failed",
        ))
        assert event is not None
        assert event.details["reason"] == expected_reason


@pytest.mark.parametrize(
    "discord_error",
    [
        discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"),
            "role assignment forbidden",
        ),
        discord.HTTPException(
            SimpleNamespace(status=400, reason="Bad Request"),
            "definite role assignment rejection",
        ),
    ],
)
@pytest.mark.asyncio
async def test_definite_discord_quarantine_assignment_rejection_blocks_role_reapplication(
    quarantine_sessions, discord_error,
):
    add_roles = AsyncMock(side_effect=discord_error)
    guild, role, member = _new_member_fixture(add_roles=add_roles)
    async with quarantine_sessions() as session:
        session.add(GuildQuarantineSettings(
            guild_id=guild.id, quarantine_role_id=role.id,
            min_account_age_days=30, enabled=True,
        ))
        await session.commit()

        with pytest.raises(QuarantineError, match="New-member role assignment has been blocked"):
            await QuarantineService(session).quarantine_if_new(member)

        add_roles.assert_awaited_once_with(
            role, reason="Calypsa account-age screening",
        )
        record = await session.scalar(select(QuarantineRecord).where(
            QuarantineRecord.guild_id == guild.id,
            QuarantineRecord.user_id == member.id,
        ))
        assert record is not None
        assert record.status == "failed"
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == guild.id,
            AuditLogEntry.event_type == "quarantine_failed",
        ))
        assert event is not None
        assert event.details["reason"] == "discord_rejected_role_assignment"


@pytest.mark.asyncio
async def test_ambiguous_quarantine_assignment_persists_unknown_recovery_record(quarantine_sessions):
    add_roles = AsyncMock(side_effect=discord.HTTPException(
        SimpleNamespace(status=500, reason="Internal Server Error"),
        "ambiguous role assignment",
    ))
    guild, role, member = _new_member_fixture(add_roles=add_roles)
    async with quarantine_sessions() as session:
        session.add(GuildQuarantineSettings(
            guild_id=guild.id, quarantine_role_id=role.id,
            min_account_age_days=30, enabled=True,
        ))
        await session.commit()
        assert not await QuarantineService(session).quarantine_if_new(member)

        record = await session.scalar(select(QuarantineRecord).where(
            QuarantineRecord.guild_id == guild.id,
            QuarantineRecord.user_id == member.id,
        ))
        assert record is not None
        assert record.status == "unknown"
        events = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == guild.id,
        ).order_by(AuditLogEntry.id))).all())
        assert [event.event_type for event in events] == [
            "member_quarantine_started",
            "member_quarantine_outcome_unknown",
        ]


@pytest.mark.asyncio
async def test_pending_and_unknown_quarantine_records_can_be_released(monkeypatch, quarantine_sessions):
    from calypsa.security import RBACService

    guild, role, member = _new_member_fixture(add_roles=AsyncMock())
    member.roles = [role]
    actor = SimpleNamespace(
        id=guild.owner_id,
        guild=guild,
        top_role=_Role(950, guild),
    )
    member.remove_roles = AsyncMock()
    monkeypatch.setattr(
        RBACService, "check", AsyncMock(return_value=SimpleNamespace(allowed=True))
    )
    async with quarantine_sessions() as session:
        record = QuarantineRecord(
            guild_id=guild.id, user_id=member.id, role_id=role.id, status="unknown",
        )
        session.add(record)
        await session.commit()

        await QuarantineService(session).release(guild, actor, member)

        stored = await session.get(QuarantineRecord, record.id)
        assert stored.status == "released"
        member.remove_roles.assert_awaited_once_with(
            role, reason=f"Quarantine released by {actor} ({actor.id})"
        )


@pytest.mark.asyncio
async def test_ambiguous_quarantine_release_keeps_unknown_recovery_state(monkeypatch, quarantine_sessions):
    from calypsa.security import RBACService

    guild, role, member = _new_member_fixture(add_roles=AsyncMock())
    member.roles = [role]
    actor = SimpleNamespace(
        id=guild.owner_id,
        guild=guild,
        top_role=_Role(950, guild),
    )
    member.remove_roles = AsyncMock(side_effect=discord.HTTPException(
        SimpleNamespace(status=500, reason="Internal Server Error"),
        "ambiguous role removal",
    ))
    monkeypatch.setattr(
        RBACService, "check", AsyncMock(return_value=SimpleNamespace(allowed=True))
    )
    async with quarantine_sessions() as session:
        record = QuarantineRecord(
            guild_id=guild.id, user_id=member.id, role_id=role.id, status="active",
        )
        session.add(record)
        await session.commit()

        with pytest.raises(QuarantineError, match="outcome is unknown"):
            await QuarantineService(session).release(guild, actor, member)

        stored = await session.get(QuarantineRecord, record.id)
        assert stored.status == "unknown"
        event = await session.scalar(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == guild.id,
            AuditLogEntry.event_type == "member_quarantine_release_outcome_unknown",
        ))
        assert event is not None

@pytest.mark.asyncio
async def test_quarantine_disable_enforces_rbac_inside_service_before_database(monkeypatch):
    from calypsa.security import RBACService

    session = Mock()
    session.get = AsyncMock()
    session.add = Mock()
    check = AsyncMock(return_value=SimpleNamespace(allowed=False))
    monkeypatch.setattr(RBACService, "check", check)
    guild, actor, _ = _quarantine_fixture()

    with pytest.raises(QuarantineError, match="automod.manage"):
        await QuarantineService(session).disable(guild, actor)

    check.assert_awaited_once()
    session.get.assert_not_awaited()
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_quarantine_disable_serializes_before_reading_configuration(monkeypatch):
    from calypsa.security import RBACService

    events = []
    settings = SimpleNamespace(enabled=True, updated_by=None)
    session = Mock()
    async def get(model, guild_id):
        events.append("read")
        assert model is GuildQuarantineSettings
        assert guild_id == 100
        return settings
    session.get = AsyncMock(side_effect=get)
    session.add = Mock()
    session.commit = AsyncMock()
    monkeypatch.setattr(
        RBACService, "check",
        AsyncMock(return_value=SimpleNamespace(allowed=True)),
    )
    guild, actor, _ = _quarantine_fixture()
    service = QuarantineService(session)

    async def serialize(guild_id):
        events.append("lock")
        assert guild_id == guild.id
    service._serialize_quarantine_settings_configuration = AsyncMock(side_effect=serialize)

    await service.disable(guild, actor)

    assert events == ["lock", "read"]
    service._serialize_quarantine_settings_configuration.assert_awaited_once_with(guild.id)
    assert settings.enabled is False
    assert settings.updated_by == actor.id
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_quarantine_disable_preserves_guild_owner_rbac_bypass(monkeypatch):
    from calypsa.security import RBACService

    settings = SimpleNamespace(enabled=True, updated_by=None)
    session = Mock()
    session.get = AsyncMock(return_value=settings)
    session.add = Mock()
    session.commit = AsyncMock()
    subjects = []

    async def allow_owner(self, subject, permission):
        subjects.append(subject)
        assert permission == "automod.manage"
        return SimpleNamespace(allowed=subject.is_guild_owner)

    monkeypatch.setattr(RBACService, "check", allow_owner)
    guild, actor, _ = _quarantine_fixture()

    await QuarantineService(session).disable(guild, actor)

    assert len(subjects) == 1
    assert subjects[0].is_guild_owner is True
    assert settings.enabled is False
    assert settings.updated_by == actor.id
    session.add.assert_called_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_quarantine_disable_rejects_actor_from_another_guild_before_rbac(monkeypatch):
    from calypsa.security import RBACService

    session = Mock()
    session.get = AsyncMock()
    check = AsyncMock()
    monkeypatch.setattr(RBACService, "check", check)
    guild, actor, _ = _quarantine_fixture()
    actor.guild = SimpleNamespace(id=999)

    with pytest.raises(QuarantineError, match="Actor must belong"):
        await QuarantineService(session).disable(guild, actor)

    check.assert_not_awaited()
    session.get.assert_not_awaited()

@pytest.mark.parametrize(
    ("enabled", "min_age_days", "role_id"),
    [
        (1, 30, 102),
        (True, True, 102),
        (True, 0, 102),
        (True, 366, 102),
        (True, 30.5, 102),
        (True, 30, True),
        (True, 30, 0),
    ],
)
@pytest.mark.asyncio
async def test_quarantine_join_rejects_corrupt_persisted_settings_before_role_or_record_access(
    enabled, min_age_days, role_id,
):
    session = Mock()
    settings = SimpleNamespace(
        guild_id=100,
        enabled=enabled,
        min_account_age_days=min_age_days,
        quarantine_role_id=role_id,
    )
    session.get = AsyncMock()
    session.scalar = AsyncMock(return_value=settings)
    session.add = Mock()

    get_role = Mock()
    guild = SimpleNamespace(
        id=100, owner_id=999, me=SimpleNamespace(
            top_role=SimpleNamespace(__ge__=lambda self, other: False),
            guild_permissions=SimpleNamespace(manage_roles=True),
        ),
        get_role=get_role,
    )
    member = SimpleNamespace(
        id=101, guild=guild, bot=False,
        created_at=datetime.now(UTC) - timedelta(days=1),
        add_roles=AsyncMock(),
    )

    with pytest.raises(QuarantineError, match="quarantine"):
        await QuarantineService(session).quarantine_if_new(member)

    session.scalar.assert_awaited_once()
    session.get.assert_not_awaited()
    session.add.assert_not_called()
    member.add_roles.assert_not_awaited()
    get_role.assert_not_called()


@pytest.mark.asyncio
async def test_quarantine_release_rejects_corrupt_saved_role_id_before_discord(monkeypatch):
    from calypsa.security import RBACService

    guild = SimpleNamespace(id=100, owner_id=101, get_role=Mock())
    actor = SimpleNamespace(id=101, guild=guild, top_role=object())
    target = SimpleNamespace(
        id=102, guild=guild, roles=[], remove_roles=AsyncMock(),
    )
    record = SimpleNamespace(
        role_id=True, status="active", released_by=None, released_at=None,
    )
    session = Mock()
    session.scalar = AsyncMock(return_value=record)
    session.add = Mock()
    session.commit = AsyncMock()
    monkeypatch.setattr(
        RBACService, "check",
        AsyncMock(return_value=SimpleNamespace(allowed=True)),
    )

    with pytest.raises(QuarantineError, match="Stored quarantine role ID"):
        await QuarantineService(session).release(guild, actor, target)

    guild.get_role.assert_not_called()
    target.remove_roles.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_quarantine_join_rejects_unknown_persisted_record_state_before_role_assignment(
    quarantine_sessions,
):
    add_roles = AsyncMock()
    guild, role, member = _new_member_fixture(add_roles=add_roles)
    async with quarantine_sessions() as session:
        session.add(GuildQuarantineSettings(
            guild_id=guild.id, quarantine_role_id=role.id,
            min_account_age_days=30, enabled=True,
        ))
        session.add(QuarantineRecord(
            guild_id=guild.id, user_id=member.id, role_id=role.id, status="corrupt",
        ))
        await session.commit()

        with pytest.raises(QuarantineError, match="record status is malformed"):
            await QuarantineService(session).quarantine_if_new(member)

        add_roles.assert_not_awaited()
        stored = await session.scalar(select(QuarantineRecord).where(
            QuarantineRecord.guild_id == guild.id,
            QuarantineRecord.user_id == member.id,
        ))
        assert stored.status == "corrupt"

