from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.dashboard_sessions import DashboardSessionError, DashboardSessionStore
import calypsa.dashboard_sessions as dashboard_sessions_module
from calypsa.models import Base, DashboardSession


@pytest.mark.asyncio
async def test_dashboard_session_store_encrypts_tokens_and_hashes_opaque_session_id():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        session_id = "opaque-session-id-" + "x" * 48
        created = await store.create(
            session_id,
            user_id="123456789",
            username="dashboard-user",
            access_token="discord-access-token-secret",
            refresh_token="discord-refresh-token-secret",
            expires_in=3600,
            now=now,
        )
        assert created.user_id == "123456789"
        assert created.access_token == "discord-access-token-secret"
        assert created.refresh_token == "discord-refresh-token-secret"

        async with sessions() as session:
            row = await session.scalar(select(DashboardSession))
            assert row is not None
            assert row.session_id_hash != session_id
            assert "discord-access-token-secret" not in row.access_token_ciphertext
            assert "discord-refresh-token-secret" not in row.refresh_token_ciphertext
            assert row.access_token_ciphertext != "discord-access-token-secret"

        loaded = await store.get(session_id, now=now + timedelta(minutes=1))
        assert loaded is not None
        assert loaded.username == "dashboard-user"
        assert loaded.access_token == "discord-access-token-secret"
        assert loaded.refresh_token == "discord-refresh-token-secret"
        assert loaded.access_token_expires_at.replace(tzinfo=UTC) == now + timedelta(hours=1)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_store_revokes_and_prunes_expired_sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        active_id = "active-session-id-" + "a" * 48
        old_id = "old-session-id-" + "b" * 48
        await store.create(
            active_id, user_id="100", username="active", access_token="access-a",
            refresh_token="refresh-a", expires_in=3600, now=now,
        )
        await store.create(
            old_id, user_id="200", username="old", access_token="access-b",
            refresh_token="refresh-b", expires_in=3600, now=now - timedelta(days=61),
        )
        assert await store.revoke(active_id, now=now + timedelta(minutes=1)) is True
        assert await store.revoke(active_id, now=now + timedelta(minutes=2)) is False
        assert await store.get(active_id, now=now + timedelta(minutes=2)) is None
        assert await store.get(old_id, now=now) is None
        assert await store.prune(now=now) == 1
        async with sessions() as session:
            remaining = list((await session.scalars(select(DashboardSession))).all())
            assert len(remaining) == 1
            assert remaining[0].revoked_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_store_rejects_short_ids_bad_lifetimes_and_wrong_encryption_key():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        with pytest.raises(DashboardSessionError):
            await store.get("too-short")
        with pytest.raises(DashboardSessionError):
            await store.create(
                "opaque-session-id-" + "z" * 48, user_id="300", username="bad",
                access_token="access", refresh_token="refresh", expires_in=0,
            )
        session_id = "opaque-session-id-" + "z" * 48
        await store.create(
            session_id, user_id="300", username="good", access_token="access",
            refresh_token="refresh", expires_in=3600,
        )
        wrong_store = DashboardSessionStore(sessions, "another-long-random-dashboard-secret-value")
        with pytest.raises(DashboardSessionError):
            await wrong_store.get(session_id)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_identity_lookup_does_not_decrypt_oauth_tokens(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        session_id = "identity-session-id-" + "i" * 48
        await store.create(
            session_id, user_id="456", username="identity-user",
            access_token="access-secret", refresh_token="refresh-secret",
            expires_in=3600, now=now,
        )
        def fail_decrypt(_value: str) -> str:
            raise AssertionError("identity lookup must not decrypt OAuth credentials")
        monkeypatch.setattr(store, "_decrypt", fail_decrypt)
        identity = await store.get_identity(session_id, now=now + timedelta(minutes=1))
        assert identity is not None
        assert identity.user_id == "456"
        assert identity.username == "identity-user"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_pruning_processes_only_one_bounded_batch():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        for index in range(3):
            await store.create(
                f"expired-session-{index}-" + "x" * 40,
                user_id=str(700 + index), username=f"old-{index}",
                access_token="old-access", refresh_token="old-refresh",
                expires_in=3600, now=now - timedelta(days=61),
            )
        assert await store.prune(now=now, batch_size=2) == 2
        assert await store.prune(now=now, batch_size=2) == 1
        with pytest.raises(ValueError):
            await store.prune(now=now, batch_size=0)
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_dashboard_session_refresh_reuses_rotated_credentials_for_stale_refresh_token():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        session_id = "refresh-session-id-" + "r" * 48
        await store.create(
            session_id, user_id="456", username="refresh-user",
            access_token="old-access", refresh_token="old-refresh",
            expires_in=3600, now=now,
        )
        calls = 0

        async def rotate():
            nonlocal calls
            calls += 1
            return "new-access", "new-refresh", 3600

        first = await store.refresh_tokens(
            session_id, expected_refresh_token="old-refresh", refresh=rotate,
            now=now + timedelta(minutes=1),
        )
        second = await store.refresh_tokens(
            session_id, expected_refresh_token="old-refresh", refresh=rotate,
            now=now + timedelta(minutes=2),
        )

        assert first is not None and first.access_token == "new-access"
        assert second is not None and second.access_token == "new-access"
        assert second.refresh_token == "new-refresh"
        assert calls == 1
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_dashboard_session_refresh_rechecks_expiry_after_waiting_for_row_lock(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        created_at = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        expires_at = created_at + timedelta(days=30)
        session_id = "lock-expiry-session-" + "l" * 40
        await store.create(
            session_id, user_id="456", username="lock-expiry-user",
            access_token="old-access", refresh_token="old-refresh",
            expires_in=1, now=created_at,
        )
        calls = 0

        class Clock:
            @staticmethod
            def now(_tz):
                return next(clock_values)

        clock_values = iter((expires_at - timedelta(seconds=1), expires_at + timedelta(seconds=1)))
        monkeypatch.setattr(dashboard_sessions_module, "datetime", Clock)

        async def should_not_refresh():
            nonlocal calls
            calls += 1
            return "new-access", "new-refresh", 3600

        result = await store.refresh_tokens(
            session_id, expected_refresh_token="old-refresh", refresh=should_not_refresh,
        )
        assert result is None
        assert calls == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_refresh_does_not_persist_tokens_after_absolute_expiry(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        created_at = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        expires_at = created_at + timedelta(days=30)
        session_id = "callback-expiry-session-" + "c" * 40
        await store.create(
            session_id, user_id="456", username="callback-expiry-user",
            access_token="old-access", refresh_token="old-refresh",
            expires_in=1, now=created_at,
        )

        class Clock:
            @staticmethod
            def now(_tz):
                return next(clock_values)

        clock_values = iter((
            expires_at - timedelta(seconds=2),
            expires_at - timedelta(seconds=1),
            expires_at + timedelta(seconds=1),
        ))
        monkeypatch.setattr(dashboard_sessions_module, "datetime", Clock)

        async def slow_refresh():
            return "rotated-access", "rotated-refresh", 3600

        result = await store.refresh_tokens(
            session_id, expected_refresh_token="old-refresh", refresh=slow_refresh,
        )
        assert result is None
        stored = await store.get(session_id, now=expires_at - timedelta(seconds=1))
        assert stored is not None
        assert stored.access_token == "old-access"
        assert stored.refresh_token == "old-refresh"
    finally:
        await engine.dispose()



@pytest.mark.asyncio
@pytest.mark.parametrize("expires_in", [True, False, 1.5, 0, 31_536_001])
async def test_dashboard_session_store_rejects_non_integer_or_out_of_range_token_lifetimes(expires_in):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        with pytest.raises(DashboardSessionError):
            await store.create(
                "strict-lifetime-session-" + "s" * 40,
                user_id="123456789",
                username="strict-user",
                access_token="access",
                refresh_token="refresh",
                expires_in=expires_in,
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_store_update_tokens_rejects_boolean_and_float_lifetimes():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        session_id = "strict-update-session-" + "u" * 40
        await store.create(
            session_id, user_id="123456789", username="strict-user",
            access_token="access", refresh_token="refresh", expires_in=3600,
        )
        for invalid_lifetime in (True, False, 3600.5, 0, 31_536_001):
            with pytest.raises(DashboardSessionError):
                await store.update_tokens(
                    session_id,
                    access_token="new-access",
                    refresh_token="new-refresh",
                    expires_in=invalid_lifetime,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_store_hash_rejects_non_string_identifiers():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
    for invalid_id in (None, 12345, b"x" * 40, "short", "x" * 129, "x" * 31 + "é", "x" * 31 + "."):
        with pytest.raises(DashboardSessionError):
            await store.get_identity(invalid_id)
    assert len(store._session_hash("x" * 128)) == 64
    await engine.dispose()



@pytest.mark.asyncio
async def test_dashboard_session_revocation_erases_encrypted_oauth_credentials_immediately():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        session_id = "revoke-erases-tokens-" + "v" * 40
        await store.create(
            session_id, user_id="123456789", username="revoke-user",
            access_token="sensitive-access-token",
            refresh_token="sensitive-refresh-token",
            expires_in=3600,
        )

        assert await store.revoke(session_id) is True
        async with sessions() as session:
            row = await session.scalar(select(DashboardSession))
            assert row is not None
            assert row.revoked_at is not None
            assert store._decrypt(row.access_token_ciphertext) == ""
            assert store._decrypt(row.refresh_token_ciphertext) == ""
            assert row.access_token_expires_at.replace(tzinfo=UTC) == row.revoked_at.replace(tzinfo=UTC)
    finally:
        await engine.dispose()



@pytest.mark.asyncio
@pytest.mark.parametrize("user_id", ["0", "9223372036854775808", "9" * 20, "not-a-snowflake", "١٢٣٤٥٦٧٨٩", "１２３４５６７８９"])
async def test_dashboard_session_store_rejects_invalid_discord_user_ids(user_id):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        with pytest.raises(DashboardSessionError):
            await store.create(
                "invalid-user-id-session-" + "z" * 40,
                user_id=user_id,
                username="invalid-id",
                access_token="access",
                refresh_token="refresh",
                expires_in=3600,
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_store_requires_timezone_aware_timestamps_for_all_operations():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
        session_id = "timezone-aware-session-" + "t" * 40
        naive = datetime(2026, 12, 20, 12, 0)

        with pytest.raises(DashboardSessionError, match="timezone-aware"):
            await store.create(
                session_id, user_id="123456789", username="timezone-user",
                access_token="access", refresh_token="refresh", expires_in=3600, now=naive,
            )

        aware = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        await store.create(
            session_id, user_id="123456789", username="timezone-user",
            access_token="access", refresh_token="refresh", expires_in=3600, now=aware,
        )

        async def refresh():
            return "new-access", "new-refresh", 3600

        operations = (
            store.get(session_id, now=naive),
            store.get_identity(session_id, now=naive),
            store.update_tokens(
                session_id, access_token="new-access", refresh_token="new-refresh",
                expires_in=3600, now=naive,
            ),
            store.refresh_tokens(
                session_id, expected_refresh_token="refresh", refresh=refresh, now=naive,
            ),
            store.revoke(session_id, now=naive),
            store.prune(now=naive),
        )
        for operation in operations:
            with pytest.raises(DashboardSessionError, match="timezone-aware"):
                await operation
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_session_prune_rejects_boolean_and_non_integer_limits():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    store = DashboardSessionStore(sessions, "a-long-random-dashboard-secret-value")
    for retention_days in (True, 1.5, 0, 366):
        with pytest.raises(ValueError, match="retention"):
            await store.prune(retention_days=retention_days)
    for batch_size in (True, 1.5, 0, 5001):
        with pytest.raises(ValueError, match="batch"):
            await store.prune(batch_size=batch_size)
    await engine.dispose()
