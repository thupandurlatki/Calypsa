from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, ScheduledJob
from calypsa.scheduler import SchedulerService


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(ScheduledJob).where(ScheduledJob.guild_id == guild_id))


async def test_concurrent_scheduler_completion_and_failure_are_single_use():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_301
    now = datetime.now(UTC)
    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            service = SchedulerService(session)
            job = await service.enqueue(
                guild_id=guild_id,
                job_type="reminder",
                payload={},
                run_at=now - timedelta(seconds=1),
                max_attempts=1,
            )
            job_id = job.id

        async with session_factory() as session, session.begin():
            claimed = (await SchedulerService(session).claim_due(
                now=now, lease_seconds=30,
            ))[0]
            lease_token = claimed.lease_token

        async def complete() -> bool:
            async with session_factory() as session, session.begin():
                return await SchedulerService(session).complete(
                    job_id=job_id, lease_token=lease_token, now=now,
                )

        async def fail() -> bool:
            async with session_factory() as session, session.begin():
                return await SchedulerService(session).fail(
                    job_id=job_id, lease_token=lease_token,
                    error="competing terminal transition", now=now,
                )

        outcomes = await asyncio.gather(complete(), fail())
        assert sum(outcomes) == 1

        async with session_factory() as session:
            stored = await session.get(ScheduledJob, job_id)
            assert stored.status in {"succeeded", "failed"}
            assert stored.lease_token is None
            assert stored.lease_expires_at is None
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()



class _PauseAfterScalar:
    """Pause after cancellation reads its row but before it can mutate it."""

    def __init__(self, session, selected: asyncio.Event, resume: asyncio.Event) -> None:
        self._session = session
        self._selected = selected
        self._resume = resume

    async def scalar(self, statement):
        value = await self._session.scalar(statement)
        self._selected.set()
        await self._resume.wait()
        return value

    def __getattr__(self, name):
        return getattr(self._session, name)


async def test_cancel_row_lock_prevents_worker_claim_between_read_and_update():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_356
    now = datetime.now(UTC)
    selected = asyncio.Event()
    resume = asyncio.Event()
    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id,
                job_type="reminder",
                payload={},
                run_at=now - timedelta(seconds=1),
                created_by=42,
            )
            job_id = job.id

        async def cancel_job() -> bool:
            async with session_factory() as session, session.begin():
                paused = _PauseAfterScalar(session, selected, resume)
                return await SchedulerService(paused).cancel(
                    guild_id=guild_id,
                    job_id=job_id,
                    actor_id=42,
                )

        cancel_task = asyncio.create_task(cancel_job())
        await asyncio.wait_for(selected.wait(), timeout=5)

        # The cancellation SELECT must already own the row lock. The worker uses
        # FOR UPDATE SKIP LOCKED and must therefore leave this job untouched.
        async with session_factory() as session, session.begin():
            claimed = await SchedulerService(session).claim_due(
                now=now,
                lease_seconds=30,
            )

        resume.set()
        assert await asyncio.wait_for(cancel_task, timeout=5) is True
        assert claimed == []

        async with session_factory() as session:
            stored = await session.get(ScheduledJob, job_id)
            assert stored.status == "cancelled"
            assert stored.lease_token is None
            assert stored.lease_expires_at is None
    finally:
        resume.set()
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()



async def test_concurrent_exhausted_lease_creates_one_failure_audit_event():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_358
    now = datetime.now(UTC)
    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id,
                job_type="reminder",
                payload={},
                run_at=now - timedelta(seconds=1),
                max_attempts=1,
            )
            job_id = job.id

        async with session_factory() as session, session.begin():
            claimed = (await SchedulerService(session).claim_due(
                now=now, lease_seconds=30,
            ))[0]
            assert claimed.attempts == 1

        async def recover_expired_lease() -> list[int]:
            async with session_factory() as session, session.begin():
                result = await SchedulerService(session).claim_due(
                    now=now + timedelta(seconds=31),
                )
                return [item.id for item in result]

        outcomes = await asyncio.gather(
            recover_expired_lease(),
            recover_expired_lease(),
        )
        assert outcomes == [[], []]

        async with session_factory() as session:
            stored = await session.get(ScheduledJob, job_id)
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "scheduled_job_failed",
            ))).all())
            assert stored.status == "failed"
            assert stored.lease_token is None
            assert len(events) == 1
            assert events[0].details["job_id"] == job_id
            assert events[0].details["reason"] == "worker_lease_expired"
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
