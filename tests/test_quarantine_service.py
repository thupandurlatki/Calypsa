from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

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

    with pytest.raises(QuarantineError):
        await service.disable(guild_id, actor_id)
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
