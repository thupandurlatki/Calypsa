from __future__ import annotations

import ast
import inspect
import textwrap
from types import SimpleNamespace

import pytest

from calypsa.bot import CalypsaBot
from calypsa.role_lifecycle import RoleLifecycleService


class FakeRole:
    def __init__(self, role_id: int, rank: int, *, managed: bool = False, default: bool = False):
        self.id = role_id
        self.rank = rank
        self.managed = managed
        self._default = default

    def is_default(self) -> bool:
        return self._default

    def __ge__(self, other: "FakeRole") -> bool:
        return self.rank >= other.rank


class FakeMember:
    def __init__(self, guild, *, existing_roles=None):
        self.id = 5001
        self.guild = guild
        self.roles = list(existing_roles or [])
        self.added_roles = []

    async def add_roles(self, role, *, reason: str):
        self.added_roles.append((role.id, reason))
        self.roles.append(role)


class FakeSessionContext:
    def __init__(self, database):
        self.database = database
        self.session = object()

    async def __aenter__(self):
        self.database.transaction_open = True
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        self.database.transaction_open = False
        return False


class FakeDatabase:
    def __init__(self):
        self.transaction_open = False

    def session(self):
        return FakeSessionContext(self)


@pytest.mark.asyncio
async def test_apply_persisted_roles_reapplies_only_manageable_missing_roles(monkeypatch):
    bot = object.__new__(CalypsaBot)
    bot.database = FakeDatabase()

    normal = FakeRole(8001, 1)
    high = FakeRole(8002, 6)
    managed = FakeRole(8003, 2, managed=True)
    roles = {role.id: role for role in (normal, high, managed)}
    top_role = FakeRole(9000, 5)

    guild = SimpleNamespace(
        id=950,
        me=SimpleNamespace(
            guild_permissions=SimpleNamespace(manage_roles=True),
            top_role=top_role,
        ),
    )
    guild.get_role = roles.get
    async def persisted_rows(_self, guild_id: int, user_id: int, *, limit: int = 100):
        assert (guild_id, user_id, limit) == (950, 5001, 100)
        return [
            SimpleNamespace(role_id=8001),
            SimpleNamespace(role_id=8002),
            SimpleNamespace(role_id=8003),
            SimpleNamespace(role_id=9999),
        ]

    audited = []

    async def audit_event(_guild, event_type: str, **details):
        audited.append((event_type, details))

    lock_calls = []

    async def allow_restore(_self, guild_id: int, user_id: int) -> bool:
        lock_calls.append((guild_id, user_id))
        return True

    monkeypatch.setattr(RoleLifecycleService, "lock_persistent_role_restore", allow_restore)
    monkeypatch.setattr(RoleLifecycleService, "list_persisted_roles", persisted_rows)
    bot._audit_event = audit_event

    member = FakeMember(guild)
    original_add_roles = member.add_roles

    async def assert_lock_is_held(role, *, reason: str):
        assert bot.database.transaction_open, "Quarantine lock transaction must cover Discord role edits."
        await original_add_roles(role, reason=reason)

    member.add_roles = assert_lock_is_held
    await bot._apply_persisted_roles(member)

    assert not bot.database.transaction_open
    assert lock_calls == [(950, 5001)]
    assert member.added_roles == [
        (8001, "Calypsa persisted role reapplication"),
    ]
    assert audited == [
        ("persisted_role_reapplied", {
            "target_id": 5001,
            "resource_type": "discord_role",
            "resource_id": 8001,
            "details": {"role_id": 8001},
        }),
    ]


@pytest.mark.asyncio
async def test_apply_persisted_roles_fails_closed_for_quarantined_members(monkeypatch):
    bot = object.__new__(CalypsaBot)
    bot.database = FakeDatabase()
    role = FakeRole(8001, 1)
    guild = SimpleNamespace(
        id=950,
        me=SimpleNamespace(
            guild_permissions=SimpleNamespace(manage_roles=True),
            top_role=FakeRole(9000, 5),
        ),
    )
    guild.get_role = {8001: role}.get
    member = FakeMember(guild)

    async def deny_restore(_self, guild_id: int, user_id: int) -> bool:
        assert (guild_id, user_id) == (950, 5001)
        return False

    async def persisted_rows(_self, guild_id: int, user_id: int, *, limit: int = 100):
        pytest.fail("Persisted role mappings must not be loaded for quarantined members.")

    monkeypatch.setattr(RoleLifecycleService, "lock_persistent_role_restore", deny_restore)
    monkeypatch.setattr(RoleLifecycleService, "list_persisted_roles", persisted_rows)

    await bot._apply_persisted_roles(member)

    assert member.added_roles == []


@pytest.mark.asyncio
async def test_apply_persisted_roles_is_noop_without_manage_roles(monkeypatch):
    bot = object.__new__(CalypsaBot)
    bot.database = FakeDatabase()

    role = FakeRole(8001, 1)
    guild = SimpleNamespace(
        id=950,
        me=SimpleNamespace(
            guild_permissions=SimpleNamespace(manage_roles=False),
            top_role=FakeRole(9000, 5),
        ),
    )
    guild.get_role = {8001: role}.get
    member = FakeMember(guild)

    async def persisted_rows(_self, guild_id: int, user_id: int, *, limit: int = 100):
        return [SimpleNamespace(role_id=8001)]

    monkeypatch.setattr(RoleLifecycleService, "list_persisted_roles", persisted_rows)

    await bot._apply_persisted_roles(member)

    assert member.added_roles == []



@pytest.mark.asyncio
async def test_apply_autorole_fails_closed_for_quarantined_members(monkeypatch):
    bot = object.__new__(CalypsaBot)
    bot.database = FakeDatabase()
    role = FakeRole(8001, 1)
    guild = SimpleNamespace(
        id=950,
        owner_id=9999,
        me=SimpleNamespace(
            guild_permissions=SimpleNamespace(manage_roles=True),
            top_role=FakeRole(9000, 5),
        ),
    )
    guild.get_role = {8001: role}.get
    added = []

    async def add_roles(_role, *, reason):
        added.append((_role.id, reason))

    member = SimpleNamespace(id=5001, guild=guild, bot=False, add_roles=add_roles)

    async def deny_restore(_self, guild_id: int, user_id: int) -> bool:
        assert (guild_id, user_id) == (950, 5001)
        return False

    async def unexpected_autorole_lookup(_self, guild_id: int):
        pytest.fail("Autorole configuration must not be read for quarantined members.")

    monkeypatch.setattr(RoleLifecycleService, "lock_persistent_role_restore", deny_restore)
    monkeypatch.setattr(RoleLifecycleService, "get_autorole", unexpected_autorole_lookup)

    await bot._apply_autorole(member)

    assert added == []
    assert not bot.database.transaction_open


@pytest.mark.asyncio
async def test_apply_autorole_holds_quarantine_lock_through_discord_role_edit(monkeypatch):
    bot = object.__new__(CalypsaBot)
    bot.database = FakeDatabase()
    role = FakeRole(8001, 1)
    guild = SimpleNamespace(
        id=950,
        owner_id=9999,
        me=SimpleNamespace(
            guild_permissions=SimpleNamespace(manage_roles=True),
            top_role=FakeRole(9000, 5),
        ),
    )
    guild.get_role = {8001: role}.get
    added = []
    lock_calls = []

    async def allow_restore(_self, guild_id: int, user_id: int) -> bool:
        lock_calls.append((guild_id, user_id))
        return True

    async def get_autorole(_self, guild_id: int):
        assert guild_id == 950
        return SimpleNamespace(role_id=8001)

    async def add_roles(_role, *, reason: str):
        assert bot.database.transaction_open, "Quarantine lock must cover the Discord role edit."
        added.append((_role.id, reason))

    member = SimpleNamespace(id=5001, guild=guild, bot=False, add_roles=add_roles)
    monkeypatch.setattr(RoleLifecycleService, "lock_persistent_role_restore", allow_restore)
    monkeypatch.setattr(RoleLifecycleService, "get_autorole", get_autorole)

    await bot._apply_autorole(member)

    assert lock_calls == [(950, 5001)]
    assert added == [(8001, "Calypsa automatic role assignment")]
    assert not bot.database.transaction_open


def test_member_join_gates_every_role_assignment_on_successful_quarantine_screening():
    tree = ast.parse(textwrap.dedent(inspect.getsource(CalypsaBot.on_member_join)))
    guarded = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and ast.unparse(node.test) == "not quarantined and not quarantine_check_failed"
    )
    guarded_calls = {
        ast.unparse(node.func)
        for node in ast.walk(guarded)
        if isinstance(node, ast.Call)
    }
    assert {
        "self._restore_persistent_roles",
        "self._apply_autorole",
        "self._apply_persisted_roles",
    }.issubset(guarded_calls)
