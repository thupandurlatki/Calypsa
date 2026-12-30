"""Database integration coverage for additive backup restore transactions."""
from __future__ import annotations

import asyncio
import os

import pytest
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.backups import BackupError, BackupService
from calypsa.community import CommunityService

@pytest.mark.asyncio
async def test_postgres_audit_filter_indexes_support_keyset_queries():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("audit index plans require PostgreSQL integration database")

    engine = create_async_engine(database_url)
    index_cases = (
        (
            "ix_audit_log_entries_guild_actor_target_id",
            "guild_id = :guild_id AND actor_id = :actor_id AND target_id = :target_id AND id < :before_id",
            {"guild_id": 777, "actor_id": 123, "target_id": 456, "before_id": 2_147_483_647},
        ),
        (
            "ix_audit_log_entries_guild_id_order",
            "guild_id = :guild_id AND id < :before_id",
            {"guild_id": 777, "before_id": 2_147_483_647},
        ),
        (
            "ix_audit_log_entries_guild_event_type_id",
            "guild_id = :guild_id AND event_type = :event_type AND id < :before_id",
            {"guild_id": 777, "event_type": "member_banned", "before_id": 2_147_483_647},
        ),
        (
            "ix_audit_log_entries_guild_actor_id",
            "guild_id = :guild_id AND actor_id = :actor_id AND id < :before_id",
            {"guild_id": 777, "actor_id": 123, "before_id": 2_147_483_647},
        ),
        (
            "ix_audit_log_entries_guild_target_id",
            "guild_id = :guild_id AND target_id = :target_id AND id < :before_id",
            {"guild_id": 777, "target_id": 456, "before_id": 2_147_483_647},
        ),
    )
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
                await connection.exec_driver_sql("SET LOCAL enable_bitmapscan = off")
                for index_name, predicates, parameters in index_cases:
                    exists = await connection.scalar(
                        text("SELECT to_regclass(:index_name)"),
                        {"index_name": f"public.{index_name}"},
                    )
                    assert exists is not None, f"missing PostgreSQL index: {index_name}"
                    result = await connection.execute(
                        text(
                            "EXPLAIN SELECT id FROM audit_log_entries WHERE "
                            f"{predicates} ORDER BY id DESC LIMIT 50"
                        ),
                        parameters,
                    )
                    plan = "\n".join(str(row[0]) for row in result.fetchall())
                    assert index_name in plan, plan
    finally:
        await engine.dispose()


def _integration_engine(*, concurrent: bool = False):
    database_url = os.getenv("TEST_DATABASE_URL")
    if database_url:
        return create_async_engine(database_url)
    if concurrent:
        return create_async_engine("sqlite+aiosqlite:///restore-race-fallback.sqlite")
    return create_async_engine("sqlite+aiosqlite:///:memory:")


from calypsa.models import (
    AuditLogEntry,
    Base,
    CommunityPoll,
    CommunityReport,
    GuildBackupRestoreRequest,
    GuildRole,
    RolePermission,
)


@pytest.mark.asyncio
async def test_additive_restore_remaps_role_ids_and_rolls_back_atomically():
    engine = _integration_engine()
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with sessions() as session:
            async with session.begin():
                role = GuildRole(guild_id=7001, name="Operations", priority=50, is_system=False)
                session.add(role)
                await session.flush()
                original_role_id = role.id
                session.add(RolePermission(role_id=role.id, permission="moderation.warn"))
                await session.flush()
                backup = await BackupService(session).create(7001, 9001)
                backup_id = backup.backup_id
                session.add(GuildRole(guild_id=7001, name="Existing", priority=1, is_system=False))
                await session.flush()

            async with session.begin():
                await session.execute(
                    delete(RolePermission).where(RolePermission.role_id == original_role_id)
                )
                await session.execute(delete(GuildRole).where(GuildRole.id == original_role_id))
                request, token = await BackupService(session).create_restore_request(
                    7001, 9001, backup_id
                )
                request_id = request.request_id

            # A failed outer transaction must roll back restored rows and token consumption.
            with pytest.raises(RuntimeError, match="force rollback"):
                async with session.begin():
                    await BackupService(session).restore_additive(
                        7001, 9001, request_id, token
                    )
                    raise RuntimeError("force rollback")

            assert await session.scalar(
                select(GuildRole.id).where(GuildRole.guild_id == 7001, GuildRole.name == "Operations")
            ) is None
            persisted_request = await session.scalar(
                select(GuildBackupRestoreRequest).where(
                    GuildBackupRestoreRequest.request_id == request_id
                )
            )
            assert persisted_request is not None
            assert persisted_request.consumed_at is None
            assert await session.scalar(
                select(AuditLogEntry.id).where(
                    AuditLogEntry.guild_id == 7001,
                    AuditLogEntry.event_type == "backup_restore_completed",
                )
            ) is None
            await session.commit()

            async with session.begin():
                result = await BackupService(session).restore_additive(
                    7001, 9001, request_id, token
                )
                assert result == {"added": 2, "unchanged": 0, "conflicts": 0}

            restored_role = await session.scalar(
                select(GuildRole).where(
                    GuildRole.guild_id == 7001, GuildRole.name == "Operations"
                )
            )
            assert restored_role is not None
            restored_permission = await session.scalar(
                select(RolePermission).where(
                    RolePermission.role_id == restored_role.id,
                    RolePermission.permission == "moderation.warn",
                )
            )
            assert restored_role.id != original_role_id
            assert restored_permission is not None
            assert restored_permission.role_id == restored_role.id
            await session.refresh(persisted_request)
            assert persisted_request.consumed_at is not None
            assert await session.scalar(
                select(AuditLogEntry.id).where(
                    AuditLogEntry.guild_id == 7001,
                    AuditLogEntry.event_type == "backup_restore_completed",
                )
            ) is not None
        async with sessions() as replay_session:
            with pytest.raises(BackupError, match="invalid, expired, already used"):
                await BackupService(replay_session).restore_additive(
                    7001, 9001, request_id, token
                )
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_restore_authorization_is_bound_to_actor_guild_and_token_and_expires():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with sessions.begin() as session:
            backup = await BackupService(session).create(7101, 9101)
            backup_id = backup.backup_id
            request, token = await BackupService(session).create_restore_request(
                7101, 9101, backup_id
            )
            request_id = request.request_id

        invalid_attempts = (
            (7101, 9102, request_id, token),
            (7102, 9101, request_id, token),
            (7101, 9101, request_id, "incorrect-token"),
        )
        for guild_id, actor_id, candidate_id, candidate_token in invalid_attempts:
            async with sessions.begin() as session:
                with pytest.raises(BackupError, match="invalid, expired, already used"):
                    await BackupService(session).consume_restore_request(
                        guild_id, actor_id, candidate_id, candidate_token
                    )

        async with sessions.begin() as session:
            consumed = await BackupService(session).consume_restore_request(
                7101, 9101, request_id, token
            )
            assert consumed.request_id == request_id

        async with sessions.begin() as session:
            expired_request, expired_token = await BackupService(session).create_restore_request(
                7101, 9101, backup_id
            )
            expired_id = expired_request.request_id
            await session.execute(
                update(GuildBackupRestoreRequest)
                .where(GuildBackupRestoreRequest.request_id == expired_id)
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )

        async with sessions.begin() as session:
            with pytest.raises(BackupError, match="invalid, expired, already used"):
                await BackupService(session).consume_restore_request(
                    7101, 9101, expired_id, expired_token
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_expired_restore_authorizations_are_cleaned_in_bounded_batches():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        now = datetime.now(UTC)
        async with sessions.begin() as session:
            backup = await BackupService(session).create(7201, 9201)
            service = BackupService(session)
            requests = []
            for _ in range(3):
                request, _ = await service.create_restore_request(7201, 9201, backup.backup_id)
                requests.append(request.request_id)
            # A recently consumed record remains available for the retention window.
            retained, _ = await service.create_restore_request(7201, 9201, backup.backup_id)
            await session.execute(
                update(GuildBackupRestoreRequest)
                .where(GuildBackupRestoreRequest.request_id.in_(requests))
                .values(expires_at=now - timedelta(days=31))
            )
            await session.execute(
                update(GuildBackupRestoreRequest)
                .where(GuildBackupRestoreRequest.request_id == retained.request_id)
                .values(expires_at=now - timedelta(days=1), consumed_at=now - timedelta(days=1))
            )

        async with sessions.begin() as session:
            service = BackupService(session)
            assert await service.cleanup_expired_restore_requests(now=now, batch_size=2) == 2
        async with sessions.begin() as session:
            service = BackupService(session)
            assert await service.cleanup_expired_restore_requests(now=now, batch_size=2) == 1
            assert await service.cleanup_expired_restore_requests(now=now, batch_size=2) == 0
            remaining = list((await session.scalars(select(GuildBackupRestoreRequest))).all())
            assert len(remaining) == 1
            assert remaining[0].request_id == retained.request_id
            audit_count = await session.scalar(
                select(AuditLogEntry.id).where(
                    AuditLogEntry.guild_id == 7201,
                    AuditLogEntry.event_type == "backup_restore_authorization_created",
                )
            )
            assert audit_count is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_restore_authorization_consumption_allows_exactly_one_winner(tmp_path):
    engine = _integration_engine(concurrent=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with sessions.begin() as session:
            backup = await BackupService(session).create(7401, 9401)
            request, token = await BackupService(session).create_restore_request(
                7401, 9401, backup.backup_id
            )
            request_id = request.request_id

        start = asyncio.Event()

        async def attempt_consume():
            async with sessions.begin() as session:
                await start.wait()
                try:
                    await BackupService(session).consume_restore_request(
                        7401, 9401, request_id, token
                    )
                    return "consumed"
                except BackupError:
                    return "rejected"

        first = asyncio.create_task(attempt_consume())
        second = asyncio.create_task(attempt_consume())
        start.set()
        outcomes = await asyncio.gather(first, second)
        assert sorted(outcomes) == ["consumed", "rejected"]

        async with sessions() as session:
            request_row = await session.scalar(
                select(GuildBackupRestoreRequest).where(
                    GuildBackupRestoreRequest.request_id == request_id
                )
            )
            assert request_row is not None and request_row.consumed_at is not None
            consumed_audits = await session.scalar(
                select(AuditLogEntry.id).where(
                    AuditLogEntry.guild_id == 7401,
                    AuditLogEntry.event_type == "backup_restore_authorization_consumed",
                )
            )
            assert consumed_audits is not None
            audit_rows = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 7401,
                    AuditLogEntry.event_type == "backup_restore_authorization_consumed",
                )
            )).all())
            assert len(audit_rows) == 1
    finally:
        await engine.dispose()

 
@pytest.mark.asyncio
async def test_restore_failure_midway_rolls_back_insert_and_authorization(monkeypatch):
    engine = _integration_engine()
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with sessions.begin() as session:
            role = GuildRole(guild_id=7501, name="Recovery", priority=25, is_system=False)
            session.add(role)
            await session.flush()
            session.add(RolePermission(role_id=role.id, permission="moderation.warn"))
            await session.flush()
            backup = await BackupService(session).create(7501, 9501)
            backup_id = backup.backup_id

        async with sessions.begin() as session:
            await session.execute(delete(RolePermission).where(
                RolePermission.role_id.in_(
                    select(GuildRole.id).where(GuildRole.guild_id == 7501)
                )
            ))
            await session.execute(delete(GuildRole).where(GuildRole.guild_id == 7501))
            request, token = await BackupService(session).create_restore_request(
                7501, 9501, backup_id
            )
            request_id = request.request_id

        async with sessions() as session:
            original_flush = session.flush
            flush_count = 0

            async def fail_after_first_restored_row(*args, **kwargs):
                nonlocal flush_count
                flush_count += 1
                if flush_count == 3:
                    raise RuntimeError("injected failure after role insert")
                return await original_flush(*args, **kwargs)

            monkeypatch.setattr(session, "flush", fail_after_first_restored_row)
            with pytest.raises(RuntimeError, match="injected failure"):
                async with session.begin():
                    await BackupService(session).restore_additive(
                        7501, 9501, request_id, token
                    )

            monkeypatch.setattr(session, "flush", original_flush)

        async with sessions() as session:
            assert await session.scalar(
                select(GuildRole.id).where(
                    GuildRole.guild_id == 7501, GuildRole.name == "Recovery"
                )
            ) is None
            persisted = await session.scalar(select(GuildBackupRestoreRequest).where(
                GuildBackupRestoreRequest.request_id == request_id
            ))
            assert persisted is not None and persisted.consumed_at is None
            audit_types = set((await session.scalars(
                select(AuditLogEntry.event_type).where(AuditLogEntry.guild_id == 7501)
            )).all())
            assert "backup_restore_authorization_consumed" not in audit_types
            assert "backup_restore_completed" not in audit_types

        async with sessions.begin() as session:
            result = await BackupService(session).restore_additive(
                7501, 9501, request_id, token
            )
            assert result == {"added": 2, "unchanged": 0, "conflicts": 0}
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_postgres_dashboard_refresh_token_rotation_serializes_concurrent_workers():
    """Two API workers must never submit the same single-use refresh token."""
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("cross-worker OAuth refresh locking requires PostgreSQL")
    import secrets

    from calypsa.dashboard_sessions import DashboardSessionStore

    engine = create_async_engine(database_url, pool_size=5, max_overflow=2)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    store = DashboardSessionStore(
        sessions, "postgres-dashboard-refresh-integration-secret-value",
    )
    session_id = "postgres-refresh-" + secrets.token_urlsafe(48)
    try:
        await store.create(
            session_id,
            user_id="123456789",
            username="postgres-refresh-race",
            access_token="old-access",
            refresh_token="single-use-refresh",
            expires_in=1,
        )
        refresh_started = asyncio.Event()
        release_refresh = asyncio.Event()
        refresh_calls = 0

        async def rotate():
            nonlocal refresh_calls
            refresh_calls += 1
            refresh_started.set()
            await release_refresh.wait()
            return "rotated-access", "rotated-refresh", 3600

        first = asyncio.create_task(store.refresh_tokens(
            session_id,
            expected_refresh_token="single-use-refresh",
            refresh=rotate,
        ))
        await asyncio.wait_for(refresh_started.wait(), timeout=5)

        second_started = asyncio.Event()

        async def second_worker():
            second_started.set()
            return await store.refresh_tokens(
                session_id,
                expected_refresh_token="single-use-refresh",
                refresh=rotate,
            )

        second = asyncio.create_task(second_worker())
        await asyncio.wait_for(second_started.wait(), timeout=5)
        await asyncio.sleep(0.1)
        release_refresh.set()
        first_result, second_result = await asyncio.wait_for(
            asyncio.gather(first, second), timeout=10,
        )

        assert refresh_calls == 1
        assert first_result is not None and second_result is not None
        assert first_result.access_token == second_result.access_token == "rotated-access"
        assert first_result.refresh_token == second_result.refresh_token == "rotated-refresh"
        revocations = await asyncio.gather(
            store.revoke(session_id),
            store.revoke(session_id),
        )
        assert sorted(revocations) == [False, True]
    finally:
        await store.revoke(session_id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_concurrent_community_report_resolution_writes_one_audit_event():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("row-lock concurrency requires PostgreSQL")

    engine = create_async_engine(database_url, pool_size=5, max_overflow=2)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 738000000001
    reporter_id = 738000000002
    target_id = 738000000003
    channel_id = 738000000004
    try:
        async with sessions() as session:
            report = await CommunityService(session).create_report(
                guild_id, reporter_id, target_id, channel_id, 738000000005,
                "private PostgreSQL concurrency test reason",
            )
            report_id = report.id

        async def resolve(actor_id: int):
            async with sessions() as session:
                return await CommunityService(session).resolve_report(
                    guild_id, report_id, actor_id,
                )

        first, second = await asyncio.gather(
            resolve(738000000006),
            resolve(738000000007),
        )
        assert first is not None and second is not None
        assert first.status == second.status == "resolved"
        assert first.resolved_by == second.resolved_by
        assert first.resolved_by in {738000000006, 738000000007}

        async with sessions() as session:
            persisted = await session.scalar(
                select(CommunityReport).where(
                    CommunityReport.guild_id == guild_id,
                    CommunityReport.id == report_id,
                )
            )
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "community_report_resolved",
                AuditLogEntry.resource_id == report_id,
            ))).all())
            assert persisted is not None
            assert persisted.status == "resolved"
            assert persisted.resolved_by == first.resolved_by
            assert len(events) == 1
            assert events[0].actor_id == first.resolved_by
            assert "private PostgreSQL concurrency test reason" not in str(events[0].details)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_concurrent_community_poll_closure_writes_one_audit_event():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("row-lock concurrency requires PostgreSQL")

    engine = create_async_engine(database_url, pool_size=5, max_overflow=2)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 739000000001
    try:
        async with sessions() as session:
            poll = await CommunityService(session).create_poll(
                guild_id, 739000000002, 739000000003, 739000000004,
                "PostgreSQL concurrency poll?", ["A", "B"], timedelta(hours=1),
            )
            poll_id = poll.id

        async def close(actor_id: int):
            async with sessions() as session:
                return await CommunityService(session).close_poll(
                    guild_id, poll_id, actor_id, [5, 3],
                )

        first, second = await asyncio.gather(
            close(739000000005),
            close(739000000006),
        )
        assert first is not None and second is not None
        assert first.closed_by == second.closed_by
        assert first.closed_by in {739000000005, 739000000006}
        assert first.final_results == second.final_results == [5, 3]

        async with sessions() as session:
            persisted = await session.scalar(
                select(CommunityPoll).where(
                    CommunityPoll.guild_id == guild_id,
                    CommunityPoll.id == poll_id,
                )
            )
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "community_poll_closed",
                AuditLogEntry.resource_id == poll_id,
            ))).all())
            assert persisted is not None
            assert persisted.closed_by == first.closed_by
            assert persisted.final_results == [5, 3]
            assert len(events) == 1
            assert events[0].actor_id == first.closed_by
            assert events[0].details == {"poll_id": poll_id, "vote_totals": [5, 3]}
    finally:
        await engine.dispose()
