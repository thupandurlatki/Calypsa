from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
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
