from __future__ import annotations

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
        self.guild = guild
        self.roles = list(existing_roles or [])
        self.added_roles = []

    async def add_roles(self, role, *, reason: str):
        self.added_roles.append((role.id, reason))
        self.roles.append(role)


class FakeSessionContext:
    def __init__(self):
        self.session = object()

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeDatabase:
    def session(self):
        return FakeSessionContext()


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
    member = FakeMember(guild)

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

    monkeypatch.setattr(RoleLifecycleService, "list_persisted_roles", persisted_rows)
    bot._audit_event = audit_event

    await bot._apply_persisted_roles(
        FakeMember(guild)
    )

    assert member.added_roles == []
    # The join member passed above is distinct; exercise the actual member separately.
    actual = FakeMember(guild)
    await bot._apply_persisted_roles(actual)
    assert actual.added_roles == [
        (8001, "Calypsa persisted role reapplication"),
    ]
    assert audited == [
        ("persisted_role_reapplied", {"role_id": 8001}),
    ]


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
