from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, Base, GuildWarningPolicy
from calypsa.moderation import ModerationError, ModerationService


pytestmark = pytest.mark.asyncio


async def _database():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, sessions


async def test_warning_policy_configuration_requires_permission_and_audits_owner_updates():
    engine, sessions = await _database()
    guild = SimpleNamespace(id=2201, owner_id=2202)
    owner = SimpleNamespace(id=guild.owner_id, guild=guild)
    unauthorized = SimpleNamespace(id=2203, guild=guild)
    try:
        async with sessions() as session:
            service = ModerationService(session)
            with pytest.raises(ModerationError, match="moderation.warning_policy.manage"):
                await service.configure_warning_policy(
                    guild, unauthorized, enabled=True, threshold=3,
                )
            assert await session.get(GuildWarningPolicy, guild.id) is None
            assert await session.scalar(select(AuditLogEntry.id)) is None

            policy = await service.configure_warning_policy(
                guild, owner, enabled=True, threshold=4,
                window_days=14, timeout_minutes=90,
            )
            assert policy.enabled is True
            assert policy.threshold == 4
            assert policy.window_seconds == 14 * 86400
            assert policy.timeout_seconds == 90 * 60
            assert policy.updated_by == owner.id

            policy = await service.configure_warning_policy(
                guild, owner, enabled=False, threshold=5,
                window_days=21, timeout_minutes=120,
            )
            assert policy.enabled is False
            assert policy.threshold == 5
            assert policy.window_seconds == 21 * 86400
            assert policy.timeout_seconds == 120 * 60

            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "moderation_warning_policy_configured",
            ).order_by(AuditLogEntry.id))).all())
            assert len(events) == 2
            assert events[0].actor_id == owner.id
            assert events[0].details == {
                "previous": None,
                "enabled": True,
                "threshold": 4,
                "window_days": 14,
                "timeout_minutes": 90,
            }
            assert events[1].details == {
                "previous": {
                    "enabled": True,
                    "threshold": 4,
                    "window_days": 14,
                    "timeout_minutes": 90,
                },
                "enabled": False,
                "threshold": 5,
                "window_days": 21,
                "timeout_minutes": 120,
            }
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("enabled", 1, "boolean"),
        ("enabled", "true", "boolean"),
        ("threshold", True, "integer"),
        ("threshold", 1, "integer"),
        ("threshold", 11, "integer"),
        ("window_days", True, "integer"),
        ("window_days", 0, "integer"),
        ("window_days", 91, "integer"),
        ("timeout_minutes", False, "integer"),
        ("timeout_minutes", 0, "integer"),
        ("timeout_minutes", 40321, "integer"),
    ],
)
async def test_warning_policy_configuration_rejects_malformed_values(field, value, message):
    engine, sessions = await _database()
    guild = SimpleNamespace(id=2211, owner_id=2212)
    owner = SimpleNamespace(id=guild.owner_id, guild=guild)
    try:
        async with sessions() as session:
            service = ModerationService(session)
            invalid_values = {"enabled": True}
            invalid_values[field] = value
            with pytest.raises(ValueError, match=message):
                await service.configure_warning_policy(
                    guild, owner, **invalid_values,
                )
            assert await session.get(GuildWarningPolicy, guild.id) is None
            assert await session.scalar(select(AuditLogEntry.id)) is None
    finally:
        await engine.dispose()


async def test_warning_policy_configuration_rejects_actor_from_another_guild_before_writing():
    engine, sessions = await _database()
    guild = SimpleNamespace(id=2221, owner_id=2222)
    other_guild = SimpleNamespace(id=2223, owner_id=2224)
    actor = SimpleNamespace(id=2225, guild=other_guild)
    try:
        async with sessions() as session:
            with pytest.raises(ModerationError, match="belong to the server"):
                await ModerationService(session).configure_warning_policy(
                    guild, actor, enabled=True,
                )
            assert await session.get(GuildWarningPolicy, guild.id) is None
            assert await session.scalar(select(AuditLogEntry.id)) is None
    finally:
        await engine.dispose()
