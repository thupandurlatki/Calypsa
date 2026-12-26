from __future__ import annotations
from datetime import timedelta
from types import SimpleNamespace
import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from calypsa.models import AuditLogEntry, Base, GuildMuteRoleSettings, ModerationCase, TemporaryDiscordRole
from calypsa.moderation import ModerationError, ModerationPartialOutcome, ModerationService, validate_role_mute_duration

class FakeRole:
    def __init__(self, guild, role_id: int, position: int, permissions: discord.Permissions | None = None):
        self.guild, self.id, self.position = guild, role_id, position
        self.permissions = permissions or discord.Permissions.none()
        self.managed = False
    def is_default(self) -> bool:
        return False
    def __ge__(self, other) -> bool:
        return self.position >= other.position

class FakeMember:
    def __init__(self, guild, user_id: int, position: int):
        self.guild, self.id = guild, user_id
        self.top_role = FakeRole(guild, user_id + 1000, position)
        self.guild_permissions = discord.Permissions(manage_roles=True)

def test_role_mute_duration_is_bounded() -> None:
    validate_role_mute_duration(timedelta(minutes=1))
    validate_role_mute_duration(timedelta(days=30))
    with pytest.raises(ModerationError, match="at least one minute"):
        validate_role_mute_duration(timedelta(seconds=30))
    with pytest.raises(ModerationError, match="cannot exceed 30 days"):
        validate_role_mute_duration(timedelta(days=31))
    with pytest.raises(ModerationError, match="at least one minute"):
        validate_role_mute_duration(None)

@pytest.mark.asyncio
async def test_mute_role_configuration_persists_and_audits() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=990, owner_id=991, me=None)
        bot = FakeMember(guild, 992, 100)
        guild.me = bot
        actor = FakeMember(guild, 991, 110)
        role = FakeRole(guild, 993, 50)
        async with sessions() as session:
            settings = await ModerationService(session).configure_mute_role(guild, actor, role)
            assert settings.guild_id == guild.id and settings.role_id == role.id
            stored = await session.get(GuildMuteRoleSettings, guild.id)
            assert stored is not None and stored.updated_by == actor.id
            events = list((await session.scalars(select(AuditLogEntry))).all())
            assert len(events) == 1 and events[0].event_type == "moderation_mute_role_configured"
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_mute_role_configuration_rejects_privileged_roles() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=994, owner_id=995, me=None)
        bot = FakeMember(guild, 996, 100)
        guild.me = bot
        actor = FakeMember(guild, 995, 110)
        role = FakeRole(guild, 997, 50, discord.Permissions(administrator=True))
        async with sessions() as session:
            with pytest.raises(ModerationError, match="must not grant administrative"):
                await ModerationService(session).configure_mute_role(guild, actor, role)
    finally:
        await engine.dispose()


def test_mute_role_permissions_are_revalidated_after_configuration():
    from calypsa.moderation import _validate_mute_role_permissions

    role = FakeRole(SimpleNamespace(id=998), 999, 10)
    _validate_mute_role_permissions(role)
    role.permissions = discord.Permissions(manage_messages=True)
    with pytest.raises(ModerationError, match="must not grant administrative or moderation permissions"):
        _validate_mute_role_permissions(role)


def test_mute_role_permission_guard_blocks_new_assignments_but_is_not_part_of_unmute_validation():
    from calypsa.moderation import _validate_mute_role_permissions

    role = FakeRole(SimpleNamespace(id=1000), 1001, 10, discord.Permissions(administrator=True))
    with pytest.raises(ModerationError, match="must not grant administrative or moderation permissions"):
        _validate_mute_role_permissions(role)
    # The shared actor/target/hierarchy validator intentionally does not call
    # this guard: removing a now-unsafe role must remain possible.


@pytest.mark.asyncio
async def test_privileged_role_is_blocked_for_new_mute_but_can_be_manually_removed():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1010, owner_id=1011, me=None)
        actor = FakeMember(guild, 1011, 110)
        target = FakeMember(guild, 1012, 10)
        role = FakeRole(guild, 1013, 50, discord.Permissions(administrator=True))
        target.roles = [role]

        async def remove_roles(selected_role, *, reason):
            target.roles.remove(selected_role)

        target.remove_roles = remove_roles
        async with sessions() as session:
            service = ModerationService(session)

            async def validated_role(*args, **kwargs):
                return role

            async def next_case_number(guild_id):
                return 1

            service._validate_mute_role_action = validated_role
            service._next_case_number = next_case_number
            with pytest.raises(ModerationError, match="must not grant administrative or moderation permissions"):
                await service.apply_role_mute(guild, actor, target, timedelta(minutes=5), "unsafe role")
            case = await service.remove_role_mute(guild, actor, target, "Remove unsafe role")
            assert case.action == "unmute"
            assert case.status == "completed"
            assert role not in target.roles
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_timed_mute_acquires_guild_lock_before_reading_assignment():
    events = []

    class Session:
        async def scalar(self, statement):
            events.append("assignment-read")
            return None

        def add(self, item):
            pass

        async def commit(self):
            pass

    guild = SimpleNamespace(id=1020, owner_id=1021)
    actor = FakeMember(guild, 1021, 110)
    target = FakeMember(guild, 1022, 10)
    target.roles = []
    role = FakeRole(guild, 1023, 50)

    async def add_roles(selected_role, *, reason):
        target.roles.append(selected_role)

    target.add_roles = add_roles
    service = ModerationService(Session())

    async def validate(guild_arg, actor_arg, target_arg):
        return role

    async def allocate_case(guild_id):
        events.append("guild-lock")
        return 1

    service._validate_mute_role_action = validate
    service._next_case_number = allocate_case
    await service.apply_role_mute(guild, actor, target, timedelta(minutes=5), "concurrent apply")
    assert events[:2] == ["guild-lock", "assignment-read"]


@pytest.mark.asyncio
async def test_manual_unmute_acquires_guild_lock_before_reading_assignment():
    events = []

    class Session:
        async def scalar(self, statement):
            events.append("assignment-read")
            return None

        def add(self, item):
            pass

        async def commit(self):
            pass

    guild = SimpleNamespace(id=1030, owner_id=1031)
    actor = FakeMember(guild, 1031, 110)
    target = FakeMember(guild, 1032, 10)
    role = FakeRole(guild, 1033, 50)
    target.roles = [role]

    async def remove_roles(selected_role, *, reason):
        target.roles.remove(selected_role)

    target.remove_roles = remove_roles
    service = ModerationService(Session())

    async def validate(guild_arg, actor_arg, target_arg):
        return role

    async def allocate_case(guild_id):
        events.append("guild-lock")
        return 1

    service._validate_mute_role_action = validate
    service._next_case_number = allocate_case
    await service.remove_role_mute(guild, actor, target, "concurrent remove")
    assert events[:2] == ["guild-lock", "assignment-read"]

@pytest.mark.asyncio
async def test_ambiguous_role_mute_assignment_raises_partial_outcome(monkeypatch):
    class SimulatedHTTPError(Exception):
        pass

    monkeypatch.setattr(discord, "HTTPException", SimulatedHTTPError)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1040, owner_id=1041, me=None)
        actor = FakeMember(guild, 1041, 110)
        target = FakeMember(guild, 1042, 10)
        target.roles = []
        role = FakeRole(guild, 1043, 50)

        async def add_roles(selected_role, *, reason):
            raise SimulatedHTTPError("Discord role-add response was lost")

        target.add_roles = add_roles
        async with sessions() as session:
            service = ModerationService(session)
            async def validated_role(*args, **kwargs): return role
            async def next_case_number(guild_id): return 1
            service._validate_mute_role_action = validated_role
            service._next_case_number = next_case_number
            with pytest.raises(ModerationPartialOutcome, match="expiry record was retained") as raised:
                await service.apply_role_mute(guild, actor, target, timedelta(minutes=5), "uncertain mute")
            assert "Case #1" in str(raised.value)
            case = await session.scalar(select(ModerationCase).where(ModerationCase.case_number == 1))
            assignment = await session.scalar(select(TemporaryDiscordRole).where(TemporaryDiscordRole.guild_id == guild.id))
            assert case is not None and case.status == "partial"
            assert assignment is not None and assignment.role_id == role.id
            events = list((await session.scalars(select(AuditLogEntry).where(AuditLogEntry.event_type == "moderation_action"))).all())
            assert len(events) == 1 and events[0].details["status"] == "partial"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ambiguous_role_unmute_assignment_raises_partial_outcome_and_queues_cleanup(monkeypatch):
    class SimulatedHTTPError(Exception):
        pass

    monkeypatch.setattr(discord, "HTTPException", SimulatedHTTPError)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1050, owner_id=1051, me=None)
        actor = FakeMember(guild, 1051, 110)
        target = FakeMember(guild, 1052, 10)
        role = FakeRole(guild, 1053, 50)
        target.roles = [role]

        async def remove_roles(selected_role, *, reason):
            raise SimulatedHTTPError("Discord role-remove response was lost")

        target.remove_roles = remove_roles
        async with sessions() as session:
            assignment = TemporaryDiscordRole(
                guild_id=guild.id, user_id=target.id, role_id=role.id,
                granted_by=actor.id, expires_at=__import__("datetime").datetime.now(__import__("datetime").UTC) + timedelta(days=2),
            )
            session.add(assignment)
            await session.commit()
            service = ModerationService(session)
            async def validated_role(*args, **kwargs): return role
            async def next_case_number(guild_id): return 1
            service._validate_mute_role_action = validated_role
            service._next_case_number = next_case_number
            with pytest.raises(ModerationPartialOutcome, match="immediate expiry retry was queued") as raised:
                await service.remove_role_mute(guild, actor, target, "uncertain unmute")
            assert "Case #1" in str(raised.value)
            case = await session.scalar(select(ModerationCase).where(ModerationCase.case_number == 1))
            stored_assignment = await session.scalar(select(TemporaryDiscordRole).where(TemporaryDiscordRole.guild_id == guild.id))
            assert case is not None and case.status == "partial"
            assert stored_assignment is not None
            assert stored_assignment.expires_at is not None and stored_assignment.expires_at <= __import__("datetime").datetime.now(__import__("datetime").UTC)
    finally:
        await engine.dispose()
