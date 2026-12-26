from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import (
    AuditLogEntry,
    GuildAutoRole,
    ReactionRole,
    TemporaryDiscordRole,
)
from calypsa.role_lifecycle import RoleLifecycleService


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(ReactionRole).where(ReactionRole.guild_id == guild_id))
        await session.execute(delete(TemporaryDiscordRole).where(TemporaryDiscordRole.guild_id == guild_id))
        await session.execute(delete(GuildAutoRole).where(GuildAutoRole.guild_id == guild_id))


async def test_concurrent_autorole_set_and_clear_leave_state_matching_last_audit_event():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_721
    actor_id = guild_id + 1
    role_a, role_b = guild_id + 2, guild_id + 3

    async def set_role():
        async with session_factory() as session:
            await RoleLifecycleService(session).set_autorole(guild_id, role_a, actor_id)

    async def clear_role():
        async with session_factory() as session:
            await RoleLifecycleService(session).clear_autorole(guild_id, actor_id)

    async def set_other_role():
        async with session_factory() as session:
            await RoleLifecycleService(session).set_autorole(guild_id, role_b, actor_id)

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            session.add(GuildAutoRole(guild_id=guild_id, role_id=role_a, updated_by=actor_id))

        await asyncio.wait_for(asyncio.gather(set_other_role(), clear_role()), timeout=15)

        async with session_factory() as session:
            settings = await session.get(GuildAutoRole, guild_id)
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type.in_([
                    "role_autorole_configured", "role_autorole_cleared",
                ]),
            ).order_by(AuditLogEntry.id))).all())
            assert len(events) == 2
            if events[-1].event_type == "role_autorole_cleared":
                assert settings is None
            else:
                assert settings is not None
                assert settings.role_id == events[-1].resource_id == role_b
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_reaction_role_updates_serialize_same_mapping_and_audit_order():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_731
    actor_id = guild_id + 1
    message_id = guild_id + 2
    role_a, role_b = guild_id + 3, guild_id + 4

    async def configure(role_id: int):
        async with session_factory() as session:
            await RoleLifecycleService(session).add_reaction_role(
                guild_id, guild_id + 5, message_id, "✅", role_id, actor_id,
            )

    try:
        await _clear_guild(session_factory, guild_id)
        await asyncio.wait_for(asyncio.gather(
            configure(role_a), configure(role_b),
        ), timeout=15)

        async with session_factory() as session:
            mappings = list((await session.scalars(select(ReactionRole).where(
                ReactionRole.guild_id == guild_id,
                ReactionRole.message_id == message_id,
                ReactionRole.emoji == "✅",
            ))).all())
            assert len(mappings) == 1
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "reaction_role_configured",
                AuditLogEntry.resource_type == "discord_role",
            ).order_by(AuditLogEntry.id))).all())
            assert len(events) == 2
            assert mappings[0].role_id == events[-1].resource_id
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()



async def test_reaction_role_panel_shared_and_exclusive_advisory_locks_conflict_across_sessions():
    from calypsa.role_lifecycle import reaction_role_panel_access_lock

    engine = create_async_engine(_database_url(), pool_size=5, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_741
    message_id = guild_id + 1
    lock_name = f"calypsa:reaction-role-panel:guild:{guild_id}:message:{message_id}"
    lock_hash = func.hashtextextended(lock_name, 0)

    async def try_lock(lock_function) -> bool:
        async with session_factory() as probe, probe.begin():
            result = await probe.scalar(select(lock_function(lock_hash)))
            return bool(result)

    try:
        # A shared selection lock must prevent another connection from acquiring
        # the exclusive deletion lock for the same guild/message key.
        async with session_factory() as selection_session:
            async with reaction_role_panel_access_lock(
                selection_session, guild_id, message_id, shared=True,
            ):
                assert await try_lock(func.pg_try_advisory_xact_lock) is False
        assert await try_lock(func.pg_try_advisory_xact_lock) is True

        # The exclusive deletion lock must also prevent a new bot-side shared
        # selection lock from being acquired through a different connection.
        async with session_factory() as deletion_session:
            async with reaction_role_panel_access_lock(
                deletion_session, guild_id, message_id, shared=False,
            ):
                assert await try_lock(func.pg_try_advisory_xact_lock_shared) is False
        assert await try_lock(func.pg_try_advisory_xact_lock_shared) is True
    finally:
        await engine.dispose()
