from __future__ import annotations

import asyncio
import os
from datetime import timedelta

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

async def test_legacy_reaction_mapping_waits_for_panel_publish_and_then_fails_closed():
    from calypsa.role_lifecycle import reaction_role_panel_access_lock, RoleLifecycleError

    engine = create_async_engine(_database_url(), pool_size=5, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_751
    message_id = guild_id + 1
    channel_id = guild_id + 2
    panel_role_id = guild_id + 3
    legacy_role_id = guild_id + 4
    panel_locked = asyncio.Event()
    release_panel = asyncio.Event()

    async def publish_panel_mapping():
        async with session_factory() as session:
            async with reaction_role_panel_access_lock(
                session, guild_id, message_id, shared=False,
            ):
                session.add(ReactionRole(
                    guild_id=guild_id,
                    channel_id=channel_id,
                    message_id=message_id,
                    emoji="__calypsa_reaction_multi__:✅",
                    role_id=panel_role_id,
                ))
                await session.flush()
                panel_locked.set()
                await release_panel.wait()

    async def configure_legacy_mapping():
        async with session_factory() as session:
            await RoleLifecycleService(session).add_reaction_role(
                guild_id, channel_id, message_id, "✅", legacy_role_id, guild_id + 5,
            )

    panel_task = None
    legacy_task = None
    try:
        await _clear_guild(session_factory, guild_id)
        panel_task = asyncio.create_task(publish_panel_mapping())
        await asyncio.wait_for(panel_locked.wait(), timeout=5)
        legacy_task = asyncio.create_task(configure_legacy_mapping())
        await asyncio.sleep(0.05)
        assert not legacy_task.done(), "Legacy configuration must wait for the panel's exclusive lock."

        release_panel.set()
        await asyncio.wait_for(panel_task, timeout=5)
        with pytest.raises(RoleLifecycleError, match="already a Calypsa role panel"):
            await asyncio.wait_for(legacy_task, timeout=5)

        async with session_factory() as session:
            rows = list((await session.scalars(select(ReactionRole).where(
                ReactionRole.guild_id == guild_id,
                ReactionRole.message_id == message_id,
            ))).all())
            assert len(rows) == 1
            assert rows[0].emoji == "__calypsa_reaction_multi__:✅"
    finally:
        release_panel.set()
        for task in (legacy_task, panel_task):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task in (legacy_task, panel_task) if task is not None),
            return_exceptions=True,
        )
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()



async def test_temporary_role_grant_and_expiry_share_advisory_lock_across_sessions():
    engine = create_async_engine(_database_url(), pool_size=5, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_761
    user_id, role_id, actor_id = guild_id + 1, guild_id + 2, guild_id + 3
    lock_name = (
        f"calypsa:temporary-role:guild:{guild_id}:user:{user_id}:role:{role_id}"
    )
    lock_hash = func.hashtextextended(lock_name, 0)

    async def try_lock() -> bool:
        async with session_factory() as probe, probe.begin():
            return bool(await probe.scalar(
                select(func.pg_try_advisory_xact_lock(lock_hash))
            ))

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as grant_session:
            service = RoleLifecycleService(grant_session)
            assert await service.prepare_temporary_role_grant(
                guild_id, user_id, role_id,
            ) == (None, None)
            assert await try_lock() is False, "grant preparation must hold the shared assignment lock"
            record = await service.grant_temporary_role(
                guild_id, user_id, role_id, actor_id, timedelta(minutes=5),
            )
        assert await try_lock() is True, "grant commit must release the transaction lock"

        async with session_factory() as session, session.begin():
            stored = await session.get(TemporaryDiscordRole, record.id)
            assert stored is not None
            stored.expires_at = stored.expires_at - timedelta(minutes=10)

        async with session_factory() as expiry_session:
            service = RoleLifecycleService(expiry_session)
            locked = await service.lock_due_temporary_role(record.id)
            assert locked is not None
            assert await try_lock() is False, "expiry processing must hold the same assignment lock"
            assert await service.delete_temporary_role_record(
                record.id, expected_expires_at=locked.expires_at,
            )
        assert await try_lock() is True, "expiry commit must release the transaction lock"
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_temporary_role_delete_waits_for_extension_and_preserves_new_expiry(monkeypatch):
    from datetime import UTC, datetime

    engine = create_async_engine(_database_url(), pool_size=5, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_771
    user_id, role_id, actor_id = guild_id + 1, guild_id + 2, guild_id + 3
    lock_acquired = asyncio.Event()
    delete_waiting = asyncio.Event()
    release_extension = asyncio.Event()

    async def extend_timer_while_holding_lock(record_id: int):
        async with session_factory() as session:
            service = RoleLifecycleService(session)
            await service._serialize_temporary_role_assignment(guild_id, user_id, role_id)
            lock_acquired.set()
            await release_extension.wait()
            stored = await session.get(TemporaryDiscordRole, record_id)
            assert stored is not None
            stored.expires_at = datetime.now(UTC) + timedelta(minutes=45)
            await session.commit()

    async def delete_timer(record_id: int) -> bool:
        async with session_factory() as session:
            service = RoleLifecycleService(session)
            acquire = service._serialize_temporary_role_assignment

            async def announce_then_acquire(guild: int, user: int, role: int) -> None:
                delete_waiting.set()
                await acquire(guild, user, role)

            monkeypatch.setattr(service, "_serialize_temporary_role_assignment", announce_then_acquire)
            deleted = await service.delete_temporary_role_record(record_id)
            # A stale-version return must roll back its read-only transaction so
            # the transaction-scoped advisory lock is released before session close.
            async with session_factory() as probe, probe.begin():
                available = await probe.scalar(
                    select(func.pg_try_advisory_xact_lock(
                        func.hashtextextended(
                            f"calypsa:temporary-role:guild:{guild_id}:user:{user_id}:role:{role_id}",
                            0,
                        )
                    ))
                )
            assert available is True, "stale cleanup must release its advisory lock"
            return deleted

    extension_task = None
    deletion_task = None
    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session:
            record = await RoleLifecycleService(session).grant_temporary_role(
                guild_id, user_id, role_id, actor_id, timedelta(minutes=5),
            )
            record_id = record.id
        async with session_factory() as session, session.begin():
            stored = await session.get(TemporaryDiscordRole, record_id)
            assert stored is not None
            stored.expires_at = datetime.now(UTC) - timedelta(minutes=1)

        extension_task = asyncio.create_task(extend_timer_while_holding_lock(record_id))
        await asyncio.wait_for(lock_acquired.wait(), timeout=5)
        deletion_task = asyncio.create_task(delete_timer(record_id))
        await asyncio.wait_for(delete_waiting.wait(), timeout=5)
        await asyncio.sleep(0.05)
        assert not deletion_task.done(), "expiry deletion must wait for the grant/extension lock"

        release_extension.set()
        await asyncio.wait_for(extension_task, timeout=5)
        assert await asyncio.wait_for(deletion_task, timeout=5) is False

        async with session_factory() as session:
            stored = await session.get(TemporaryDiscordRole, record_id)
            assert stored is not None
            assert stored.expires_at > datetime.now(UTC)
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "temporary_role_expired",
            ))).all())
            assert events == []
    finally:
        release_extension.set()
        for task in (deletion_task, extension_task):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task in (deletion_task, extension_task) if task is not None),
            return_exceptions=True,
        )
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()



async def test_temporary_role_failed_grant_rollback_releases_lock_on_stale_expiry():
    engine = create_async_engine(_database_url(), pool_size=5, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_781
    user_id, role_id, actor_id = guild_id + 1, guild_id + 2, guild_id + 3
    lock_hash = func.hashtextextended(
        f"calypsa:temporary-role:guild:{guild_id}:user:{user_id}:role:{role_id}", 0,
    )

    async def try_lock() -> bool:
        async with session_factory() as probe, probe.begin():
            return bool(await probe.scalar(select(func.pg_try_advisory_xact_lock(lock_hash))))

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session:
            record = await RoleLifecycleService(session).grant_temporary_role(
                guild_id, user_id, role_id, actor_id, timedelta(minutes=5),
            )
            record_id = record.id
            actual_expiry = record.expires_at

        async with session_factory() as session:
            service = RoleLifecycleService(session)
            assert await service.cancel_temporary_role_grant(
                record_id,
                expected_expires_at=actual_expiry - timedelta(seconds=1),
            ) is False
            assert await try_lock() is True, (
                "stale failed-grant rollback must end its transaction and release the assignment lock"
            )

        async with session_factory() as session:
            stored = await session.get(TemporaryDiscordRole, record_id)
            assert stored is not None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "temporary_role_grant_failed",
            ))).all())
            assert events == []
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
