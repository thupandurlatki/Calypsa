from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.dashboard_extensions import register_dashboard_extension_routes
from calypsa.models import AuditLogEntry, Base, ScheduledJob


GUILD_ID = 8_000_000_000_000_009_101
CHANNEL_ID = GUILD_ID + 1
ACTOR_ID = GUILD_ID + 2


class _Database:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    @asynccontextmanager
    async def session(self):
        async with self.session_factory() as session:
            yield session


@pytest.mark.asyncio
async def test_dashboard_channel_actions_are_authorized_and_durably_queued(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, guild_id, required):
        assert guild_id == GUILD_ID
        assert required in (("channels.lock",), ("channels.slowmode",))
        return db, ACTOR_ID, {}, {
            "channels.lock": True, "channels.unlock": False, "channels.slowmode": True,
        }

    async def discord_request(method, path, **_kwargs):
        calls.append((method, path))
        if path == f"/channels/{CHANNEL_ID}":
            return {"id": str(CHANNEL_ID), "guild_id": str(GUILD_ID), "type": 0}
        raise AssertionError(f"Unexpected Discord request: {method} {path}")

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            lock_response = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lock", "channel_id": str(CHANNEL_ID)},
            )
            slow_response = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "slowmode", "channel_id": str(CHANNEL_ID), "slowmode_seconds": 120},
            )

        assert lock_response.status_code == 202
        assert slow_response.status_code == 202
        assert lock_response.json()["status"] == "queued"
        assert slow_response.json()["status"] == "queued"
        async with sessions() as session:
            jobs = list((await session.scalars(select(ScheduledJob).where(
                ScheduledJob.guild_id == GUILD_ID,
                ScheduledJob.job_type == "channel_action",
            ).order_by(ScheduledJob.id))).all())
            assert len(jobs) == 2
            assert jobs[0].payload == {
                "actor_id": ACTOR_ID, "action": "lock", "channel_id": CHANNEL_ID,
            }
            assert jobs[1].payload == {
                "actor_id": ACTOR_ID, "action": "slowmode",
                "channel_id": CHANNEL_ID, "slowmode_seconds": 120,
            }
            assert all(job.created_by == ACTOR_ID and job.max_attempts == 1 for job in jobs)
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == GUILD_ID,
                AuditLogEntry.event_type == "scheduled_job_created",
            ))).all())
            assert len(events) == 2
        assert calls == [
            ("GET", f"/channels/{CHANNEL_ID}"),
            ("GET", f"/channels/{CHANNEL_ID}"),
        ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_channel_action_rejects_wrong_guild_and_missing_permission(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, _guild_id, _required):
        return db, ACTOR_ID, {}, {
            "channels.lock": True, "channels.unlock": False, "channels.slowmode": False,
        }

    async def discord_request(method, path, **_kwargs):
        calls.append(path)
        return {"id": str(CHANNEL_ID), "guild_id": str(GUILD_ID + 99), "type": 0}

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            wrong_guild = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lock", "channel_id": str(CHANNEL_ID)},
            )
            denied = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "unlock", "channel_id": str(CHANNEL_ID)},
            )

        assert wrong_guild.status_code == 422
        assert denied.status_code == 403
        assert calls == [f"/channels/{CHANNEL_ID}"]
        async with sessions() as session:
            assert await session.scalar(select(ScheduledJob)) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_slowmode_rejects_out_of_range_before_discord_request(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, _guild_id, _required):
        return db, ACTOR_ID, {}, {"channels.slowmode": True}

    async def discord_request(method, path, **_kwargs):
        calls.append(path)
        return {"id": str(CHANNEL_ID), "guild_id": str(GUILD_ID), "type": 0}

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "slowmode", "channel_id": str(CHANNEL_ID), "slowmode_seconds": 21601},
            )
        assert response.status_code == 422
        assert calls == []
        async with sessions() as session:
            assert await session.scalar(select(ScheduledJob)) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_purge_requires_exact_confirmation_and_queues_once(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, _guild_id, _required):
        return db, ACTOR_ID, {}, {"channels.purge": True}

    async def discord_request(method, path, **_kwargs):
        calls.append((method, path))
        return {"id": str(CHANNEL_ID), "guild_id": str(GUILD_ID), "type": 0}

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            rejected = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "purge", "channel_id": str(CHANNEL_ID), "amount": 10, "confirmation": "PURGE"},
            )
            accepted = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "purge", "channel_id": str(CHANNEL_ID), "amount": 10, "confirmation": "PURGE 10"},
            )
        assert rejected.status_code == 422
        assert accepted.status_code == 202
        async with sessions() as session:
            jobs = list((await session.scalars(select(ScheduledJob).where(
                ScheduledJob.guild_id == GUILD_ID, ScheduledJob.job_type == "channel_action",
            ))).all())
            assert len(jobs) == 1
            assert jobs[0].payload == {
                "actor_id": ACTOR_ID, "action": "purge", "channel_id": CHANNEL_ID, "amount": 10,
            }
            assert jobs[0].max_attempts == 1
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == GUILD_ID,
                AuditLogEntry.event_type == "scheduled_job_created",
            ))).all())
            assert len(events) == 1
        # The invalid confirmation is rejected before contacting Discord;
        # only the confirmed purge resolves the target channel.
        assert calls == [("GET", f"/channels/{CHANNEL_ID}")]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_purge_rejects_non_text_target_and_unbounded_amount(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, _guild_id, _required):
        return db, ACTOR_ID, {}, {"channels.purge": True}

    async def discord_request(method, path, **_kwargs):
        calls.append(path)
        return {"id": str(CHANNEL_ID), "guild_id": str(GUILD_ID), "type": 2}

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            wrong_type = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "purge", "channel_id": str(CHANNEL_ID), "amount": 10, "confirmation": "PURGE 10"},
            )
            bad_amount = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "purge", "channel_id": str(CHANNEL_ID), "amount": 101, "confirmation": "PURGE 101"},
            )
        assert wrong_type.status_code == 422
        assert bad_amount.status_code == 422
        assert calls == [f"/channels/{CHANNEL_ID}"]
        async with sessions() as session:
            assert await session.scalar(select(ScheduledJob)) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_global_lockdown_modes_require_exact_confirmation_and_queue_without_channel_id(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, _guild_id, required):
        assert required == ("channels.lockdown",)
        return db, ACTOR_ID, {}, {"channels.lockdown": True}

    async def discord_request(method, path, **_kwargs):
        calls.append((method, path))
        raise AssertionError("Server-wide lockdown must not fetch an individual channel.")

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            invalid = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lockdown_full", "confirmation": "LOCKDOWN"},
            )
            full = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lockdown_full", "confirmation": "LOCKDOWN FULL"},
            )
            slow = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lockdown_slow", "slowmode_seconds": 120, "confirmation": "LOCKDOWN SLOW 120"},
            )
            disable = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lockdown_disable", "confirmation": "LOCKDOWN DISABLE"},
            )
        assert invalid.status_code == 422
        assert full.status_code == slow.status_code == disable.status_code == 202
        assert calls == []
        async with sessions() as session:
            jobs = list((await session.scalars(select(ScheduledJob).where(
                ScheduledJob.guild_id == GUILD_ID, ScheduledJob.job_type == "channel_action",
            ).order_by(ScheduledJob.id))).all())
            assert [job.payload for job in jobs] == [
                {"actor_id": ACTOR_ID, "action": "lockdown_full"},
                {"actor_id": ACTOR_ID, "action": "lockdown_slow", "slowmode_seconds": 120},
                {"actor_id": ACTOR_ID, "action": "lockdown_disable"},
            ]
            assert all(job.max_attempts == 1 for job in jobs)
            assert all("confirmation" not in job.payload for job in jobs)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_global_lockdown_rejects_missing_permission():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)

    async def dashboard_access(_request, _guild_id, _required):
        return db, ACTOR_ID, {}, {"channels.lockdown": False}

    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            denied = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "lockdown_full", "confirmation": "LOCKDOWN FULL"},
            )
        assert denied.status_code == 403
        async with sessions() as session:
            assert await session.scalar(select(ScheduledJob)) is None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("channel_type", [15, 16])
@pytest.mark.asyncio
async def test_dashboard_slowmode_accepts_forum_and_media_channels(monkeypatch, channel_type):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    calls = []

    async def dashboard_access(_request, _guild_id, required):
        assert required == ("channels.slowmode",)
        return db, ACTOR_ID, {}, {"channels.slowmode": True}

    async def discord_request(method, path, **_kwargs):
        calls.append((method, path))
        return {"id": str(CHANNEL_ID), "guild_id": str(GUILD_ID), "type": channel_type}

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                f"/api/v1/guilds/{GUILD_ID}/channels/actions",
                json={"action": "slowmode", "channel_id": str(CHANNEL_ID), "slowmode_seconds": 90},
            )
        assert response.status_code == 202
        assert response.json()["action"] == "slowmode"
        assert calls == [("GET", f"/channels/{CHANNEL_ID}")]
        async with sessions() as session:
            job = await session.scalar(select(ScheduledJob))
            assert job is not None
            assert job.payload == {
                "actor_id": ACTOR_ID,
                "action": "slowmode",
                "channel_id": CHANNEL_ID,
                "slowmode_seconds": 90,
            }
    finally:
        await engine.dispose()
