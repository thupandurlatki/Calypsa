from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import Base, ScheduledJob
from calypsa.scheduler import SchedulerError, SchedulerService
from calypsa.scheduled_worker import ScheduledJobWorker


class _TestDatabase:
    def __init__(self, sessions):
        self.sessions = sessions

    @asynccontextmanager
    async def session(self):
        async with self.sessions() as session:
            yield session


class FakeChannel:
    def __init__(self, guild):
        self.guild = guild
        self.sent = []

    async def send(self, content, *, allowed_mentions):
        self.sent.append((content, allowed_mentions))


@pytest.mark.asyncio
async def test_worker_dispatches_allowlisted_message_and_rejects_unknown_type():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = __TestDatabase(sessions)

    guild = SimpleNamespace(id=900, get_channel=lambda channel_id: channel if channel_id == 901 else None)
    channel = FakeChannel(guild)
    bot = SimpleNamespace(
        get_guild=lambda guild_id: guild if guild_id == guild.id else None,
        wait_until_ready=lambda: _ready(),
        is_closed=lambda: False,
    )

    try:
        async with sessions() as session:
            service = SchedulerService(session)
            message_job = await service.enqueue(
                guild_id=900,
                job_type="send_message",
                payload={"channel_id": 901, "content": "Scheduled announcement"},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
            )
            unknown_job = await service.enqueue(
                guild_id=900,
                job_type="untrusted_handler",
                payload={"module": "os", "call": "system"},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
            )
            await session.commit()

        worker = ScheduledJobWorker(bot, database)
        assert await worker.run_once() == 2
        assert [item[0] for item in channel.sent] == ["Scheduled announcement"]
        assert channel.sent[0][1].to_dict()["parse"] == []

        async with sessions() as session:
            stored_message = await session.get(ScheduledJob, message_job.id)
            stored_unknown = await session.get(ScheduledJob, unknown_job.id)
            assert stored_message.status == "succeeded"
            assert stored_unknown.status == "queued"
            assert stored_unknown.attempts == 1
            assert "No handler is registered" in stored_unknown.last_error
    finally:
        await engine.dispose()


async def _ready():
    return None


@pytest.mark.asyncio
async def test_worker_message_handler_rejects_cross_guild_and_mention_payloads():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    other_guild = SimpleNamespace(id=999)
    channel = FakeChannel(other_guild)
    guild = SimpleNamespace(id=900, get_channel=lambda channel_id: channel)
    bot = SimpleNamespace(get_guild=lambda guild_id: guild)
    worker = ScheduledJobWorker(bot, database)

    try:
        with pytest.raises(SchedulerError, match="does not belong"):
            await worker._send_message(900, {"channel_id": 901, "content": "@everyone"})
        channel.guild = guild
        await worker._send_message(900, {"channel_id": 901, "content": "@everyone"})
        assert channel.sent[0][1].to_dict()["parse"] == []
        with pytest.raises(SchedulerError, match="1–2000"):
            await worker._send_message(900, {"channel_id": 901, "content": " "})
        assert len(channel.sent) == 1
    finally:
        await engine.dispose()
