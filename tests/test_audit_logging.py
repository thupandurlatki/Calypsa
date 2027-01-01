from __future__ import annotations

import asyncio

import discord
import pytest

from calypsa.audit_logging import AuditNotificationDispatcher


class FakeAuditChannel:
    def __init__(self, channel_id: int = 123) -> None:
        self.id = channel_id
        self.sent: list[discord.Embed] = []

    async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
        self.sent.append(embed)


@pytest.mark.asyncio
async def test_audit_dispatcher_supervisor_restarts_after_unexpected_worker_exit() -> None:
    class RecoveringDispatcher(AuditNotificationDispatcher):
        def __init__(self) -> None:
            super().__init__(max_queue_size=1, min_interval=0)
            self.runs = 0
            self.recovered = asyncio.Event()

        async def run(self) -> None:
            self.runs += 1
            if self.runs == 1:
                raise RuntimeError("simulated worker crash")
            self.recovered.set()
            await asyncio.Event().wait()

    dispatcher = RecoveringDispatcher()
    task = asyncio.create_task(dispatcher.run_supervised(restart_delay=0.01))
    try:
        await asyncio.wait_for(dispatcher.recovered.wait(), timeout=1)
        assert dispatcher.runs == 2
        assert dispatcher.worker_restarts == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_audit_dispatcher_times_out_hung_delivery_and_continues_queue() -> None:
    started = asyncio.Event()

    class HangingChannel(FakeAuditChannel):
        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            started.set()
            await asyncio.Event().wait()

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    dispatcher.delivery_timeout_seconds = 0.01
    hanging = HangingChannel()
    healthy = FakeAuditChannel(456)
    assert dispatcher.enqueue(hanging, discord.Embed(title="May be unknown"))
    assert dispatcher.enqueue(healthy, discord.Embed(title="Next notification"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await asyncio.wait_for(dispatcher.drain(timeout=1), timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert started.is_set()
    assert dispatcher.delivery_timeouts == 1
    assert dispatcher.failed == 1
    assert dispatcher.delivered == 1
    assert [embed.title for embed in healthy.sent] == ["Next notification"]
    assert dispatcher.pending == 0
    assert dispatcher.in_flight == 0


@pytest.mark.asyncio
async def test_audit_dispatcher_delivers_queued_events_in_order() -> None:
    dispatcher = AuditNotificationDispatcher(max_queue_size=5, min_interval=0)
    channel = FakeAuditChannel()
    first = discord.Embed(title="Message Deleted")
    second = discord.Embed(title="Member Joined")

    assert dispatcher.enqueue(channel, first)
    assert dispatcher.enqueue(channel, second)
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert [embed.title for embed in channel.sent] == ["Message Deleted", "Member Joined"]
    assert dispatcher.delivered == 2
    assert dispatcher.failed == 0
    assert dispatcher.pending == 0


def test_audit_dispatcher_bounds_queue_and_counts_dropped_notifications() -> None:
    dispatcher = AuditNotificationDispatcher(max_queue_size=1, min_interval=0)
    channel = FakeAuditChannel()

    assert dispatcher.enqueue(channel, discord.Embed(title="First"))
    assert not dispatcher.enqueue(channel, discord.Embed(title="Second"))
    assert dispatcher.pending == 1
    assert dispatcher.dropped == 1


@pytest.mark.asyncio
async def test_audit_dispatcher_continues_after_channel_send_failure() -> None:
    class FailingChannel(FakeAuditChannel):
        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            raise RuntimeError("channel send failed")

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    channel = FailingChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Unavailable"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert dispatcher.failed == 1
    assert dispatcher.pending == 0



@pytest.mark.asyncio
async def test_audit_dispatcher_retries_transient_server_errors() -> None:
    class TransientHTTPError(discord.HTTPException):
        def __init__(self) -> None:
            self.status = 503
            self.retry_after = None

    class FlakyChannel(FakeAuditChannel):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            self.attempts += 1
            if self.attempts == 1:
                raise TransientHTTPError()
            self.sent.append(embed)

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    dispatcher.retry_base_seconds = 0
    channel = FlakyChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Recovered"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert channel.attempts == 2
    assert [embed.title for embed in channel.sent] == ["Recovered"]
    assert dispatcher.delivered == 1
    assert dispatcher.failed == 0
    assert dispatcher.retry_attempts == 1
    assert dispatcher.retry_exhausted == 0


@pytest.mark.asyncio
async def test_audit_dispatcher_does_not_retry_client_errors() -> None:
    class ClientHTTPError(discord.HTTPException):
        def __init__(self) -> None:
            self.status = 400

    class InvalidChannel(FakeAuditChannel):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            self.attempts += 1
            raise ClientHTTPError()

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    channel = InvalidChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Invalid"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert channel.attempts == 1
    assert dispatcher.failed == 1
    assert dispatcher.pending == 0



@pytest.mark.asyncio
async def test_audit_dispatcher_counts_exhausted_transient_retries() -> None:
    class UnavailableChannel(FakeAuditChannel):
        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            self.attempts += 1
            error = discord.HTTPException.__new__(discord.HTTPException)
            error.status = 503
            raise error

    dispatcher = AuditNotificationDispatcher(max_queue_size=1, min_interval=0)
    dispatcher.retry_base_seconds = 0
    channel = UnavailableChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Unavailable"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert channel.attempts == 3
    assert dispatcher.failed == 1
    assert dispatcher.retry_attempts == 2
    assert dispatcher.retry_exhausted == 1


@pytest.mark.asyncio
async def test_audit_dispatcher_tracks_in_flight_delivery_and_clears_it():
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingChannel(FakeAuditChannel):
        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            started.set()
            await release.wait()
            self.sent.append(embed)

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    channel = BlockingChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="In flight"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        assert dispatcher.pending == 0
        assert dispatcher.in_flight == 1
        assert dispatcher.in_flight_age_seconds >= 0
        release.set()
        await dispatcher.drain(timeout=1)
        assert dispatcher.in_flight == 0
        assert dispatcher.in_flight_started_at is None
        assert dispatcher.delivered == 1
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_audit_dispatcher_records_shutdown_drain_timeout_accounting():
    dispatcher = AuditNotificationDispatcher(max_queue_size=3)
    channel = FakeAuditChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Queued one"))
    assert dispatcher.enqueue(channel, discord.Embed(title="Queued two"))
    dispatcher.in_flight = 1

    assert dispatcher.record_shutdown_drain_timeout() == (2, 1)
    assert dispatcher.shutdown_drain_timeouts == 1
    assert dispatcher.shutdown_abandoned_pending == 2
    assert dispatcher.shutdown_interrupted_in_flight == 1
    assert dispatcher.pending == 2



@pytest.mark.asyncio
async def test_audit_dispatcher_records_queue_wait_and_delivery_duration():
    class ImmediateChannel(FakeAuditChannel):
        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            await asyncio.sleep(0)
            self.sent.append(embed)

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    channel = ImmediateChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Measured"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    wait_count, wait_avg, wait_max = dispatcher.queue_wait_metrics
    delivery_count, delivery_avg, delivery_max = dispatcher.delivery_duration_metrics
    assert wait_count == 1
    assert isinstance(wait_avg, float) and wait_avg >= 0
    assert isinstance(wait_max, float) and wait_max >= wait_avg
    assert delivery_count == 1
    assert isinstance(delivery_avg, float) and delivery_avg >= 0
    assert isinstance(delivery_max, float) and delivery_max >= delivery_avg



def test_audit_dispatcher_tracks_queue_capacity_and_high_water_mark():
    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    channel = FakeAuditChannel()

    assert dispatcher.capacity == 2
    assert dispatcher.peak_pending == 0
    assert dispatcher.enqueued == 0
    assert dispatcher.enqueue(channel, discord.Embed(title="First"))
    assert dispatcher.enqueue(channel, discord.Embed(title="Second"))
    assert not dispatcher.enqueue(channel, discord.Embed(title="Overflow"))

    assert dispatcher.pending == 2
    assert dispatcher.peak_pending == 2
    assert dispatcher.enqueued == 2
    assert dispatcher.dropped == 1


@pytest.mark.asyncio
async def test_audit_dispatcher_records_bounded_failure_diagnostics() -> None:
    class ForbiddenChannel(FakeAuditChannel):
        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            raise discord.Forbidden.__new__(discord.Forbidden)

    dispatcher = AuditNotificationDispatcher(max_queue_size=1, min_interval=0)
    channel = ForbiddenChannel(789)
    assert dispatcher.enqueue(channel, discord.Embed(title="Denied"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert dispatcher.last_failure_category == "forbidden"
    assert dispatcher.last_failure_channel_id == 789
    assert dispatcher.last_failure_at is not None
    assert dispatcher.failed == 1


@pytest.mark.asyncio
async def test_audit_emit_atomically_persists_event_and_notification_outbox():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox, GuildAuditSettings

    class FakeGuild:
        id = 777

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(guild_id=777, log_channel_id=456, enabled=True, updated_by=1))
            await session.commit()
        async with sessions() as session:
            await AuditLogService(session).emit(FakeGuild(), "member_join", actor_id=42)
        async with sessions() as session:
            entries = list((await session.scalars(select(AuditLogEntry))).all())
            outbox = list((await session.scalars(select(AuditNotificationOutbox))).all())
            assert len(entries) == len(outbox) == 1
            assert outbox[0].audit_log_entry_id == entries[0].id
            assert outbox[0].channel_id == 456
            assert outbox[0].payload["title"] == "Member Join"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_durable_worker_recovers_expired_claim_and_reclaims_row():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import DurableAuditNotificationWorker
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                entry = AuditLogEntry(guild_id=1, event_type="member_join", details={})
                session.add(entry)
                await session.flush()
                session.add(AuditNotificationOutbox(
                    audit_log_entry_id=entry.id, guild_id=1, channel_id=123,
                    payload=discord.Embed(title="Recovered").to_dict(),
                    status="processing",
                    claimed_at=datetime.now(timezone.utc) - timedelta(hours=1),
                ))
        client = discord.Client(intents=discord.Intents.none())
        worker = DurableAuditNotificationWorker(sessions, client, lease_seconds=30)
        claim = await worker._claim()
        assert claim is not None
        row_id, channel_id, payload, attempts = claim
        assert channel_id == 123 and payload["title"] == "Recovered" and attempts == 1
        async with sessions() as session:
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "processing"
            assert row.last_failure_category == "stale_lease_recovered"
        await client.close()
    finally:
        await engine.dispose()


async def _durable_worker_fixture():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import DurableAuditNotificationWorker
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with sessions() as session:
        async with session.begin():
            entry = AuditLogEntry(guild_id=1, event_type="member_join", details={})
            session.add(entry)
            await session.flush()
            row = AuditNotificationOutbox(
                audit_log_entry_id=entry.id, guild_id=1, channel_id=123,
                payload=discord.Embed(title="Delivery test").to_dict(),
            )
            session.add(row)
            await session.flush()
            row_id = row.id
    client = discord.Client(intents=discord.Intents.none())
    worker = DurableAuditNotificationWorker(sessions, client, poll_interval=0.01, min_interval=0)
    return engine, sessions, client, worker, row_id


@pytest.mark.asyncio
async def test_durable_worker_marks_successful_delivery_and_suppresses_mentions():
    engine, sessions, client, worker, row_id = await _durable_worker_fixture()

    class Channel(FakeAuditChannel):
        def __init__(self):
            super().__init__(123)
            self.allowed_mentions_seen = None

        async def send(self, *, embed, allowed_mentions):
            self.allowed_mentions_seen = allowed_mentions
            self.sent.append(embed)

    channel = Channel()
    client.get_channel = lambda channel_id: channel
    try:
        claim = await worker._claim()
        assert claim is not None
        await worker._deliver(*claim)
        async with sessions() as session:
            from calypsa.models import AuditNotificationOutbox
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "delivered"
            assert row.delivered_at is not None
            assert row.claimed_at is None
        assert len(channel.sent) == 1
        mentions = channel.allowed_mentions_seen
        assert mentions is not None
        assert mentions.everyone is False
        assert mentions.users is False
        assert mentions.roles is False
        assert mentions.replied_user is False
        assert worker.delivered == 1
    finally:
        await client.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_durable_worker_requeues_transient_rate_limit_with_bounded_delay():
    engine, sessions, client, worker, row_id = await _durable_worker_fixture()

    class RateLimitedChannel(FakeAuditChannel):
        async def send(self, *, embed, allowed_mentions):
            error = discord.HTTPException.__new__(discord.HTTPException)
            error.status = 429
            error.retry_after = 0.25
            raise error

    client.get_channel = lambda channel_id: RateLimitedChannel(channel_id)
    try:
        claim = await worker._claim()
        assert claim is not None
        await worker._deliver(*claim)
        async with sessions() as session:
            from calypsa.models import AuditNotificationOutbox
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "pending"
            assert row.last_failure_category == "http_429"
            assert row.available_at is not None
            assert row.available_at.timestamp() >= __import__("time").time() + 0.15
        assert worker.retry_attempts == 1
    finally:
        await client.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_durable_worker_marks_permanent_forbidden_delivery_failed():
    engine, sessions, client, worker, row_id = await _durable_worker_fixture()

    class ForbiddenChannel(FakeAuditChannel):
        async def send(self, *, embed, allowed_mentions):
            raise discord.Forbidden.__new__(discord.Forbidden)

    client.get_channel = lambda channel_id: ForbiddenChannel(channel_id)
    try:
        claim = await worker._claim()
        assert claim is not None
        await worker._deliver(*claim)
        async with sessions() as session:
            from calypsa.models import AuditNotificationOutbox
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "failed"
            assert row.last_failure_category == "forbidden"
            assert row.claimed_at is None
        assert worker.failed == 1
        assert worker.last_failure_category == "forbidden"
        assert worker.last_failure_channel_id == 123
    finally:
        await client.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_durable_worker_timeout_is_terminal_to_avoid_ambiguous_retry():
    engine, sessions, client, worker, row_id = await _durable_worker_fixture()
    worker.delivery_timeout_seconds = 0.1

    class SlowChannel(FakeAuditChannel):
        async def send(self, *, embed, allowed_mentions):
            await asyncio.sleep(1)

    client.get_channel = lambda channel_id: SlowChannel(channel_id)
    try:
        claim = await worker._claim()
        assert claim is not None
        await worker._deliver(*claim)
        async with sessions() as session:
            from calypsa.models import AuditNotificationOutbox
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "failed"
            assert row.last_failure_category == "timeout"
            assert row.attempts == 1
        assert worker.delivery_timeouts == 1
        assert worker.failed == 1
    finally:
        await client.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_durable_worker_claims_and_completes_pending_row_after_restart():
    engine, sessions, client, worker, row_id = await _durable_worker_fixture()

    class Channel(FakeAuditChannel):
        async def send(self, *, embed, allowed_mentions):
            self.sent.append(embed)

    channel = Channel()
    client.get_channel = lambda channel_id: channel
    try:
        claimed = await worker._claim()
        assert claimed is not None
        claimed_id, channel_id, payload, attempts = claimed
        assert claimed_id == row_id and attempts == 1
        await worker._deliver(claimed_id, channel_id, payload, attempts)
        async with sessions() as session:
            from calypsa.models import AuditNotificationOutbox
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "delivered"
            assert row.attempts == 1
        assert len(channel.sent) == 1
    finally:
        await client.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_outbox_retention_prunes_only_expired_terminal_rows_in_batches():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditOutboxRetentionWorker
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        now = datetime.now(timezone.utc)
        async with sessions() as session:
            async with session.begin():
                rows = []
                for status, age_days, delivered_offset, claimed in [
                    ("delivered", 40, 40, None),
                    ("delivered", 5, 5, None),
                    ("failed", 100, None, None),
                    ("failed", 10, None, None),
                    ("pending", 120, None, None),
                    ("processing", 120, None, now - timedelta(minutes=1)),
                ]:
                    entry = AuditLogEntry(guild_id=1, event_type="retention_test", details={})
                    session.add(entry)
                    await session.flush()
                    rows.append(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=1, channel_id=123,
                        payload={}, status=status,
                        created_at=now - timedelta(days=age_days),
                        delivered_at=(now - timedelta(days=delivered_offset)) if delivered_offset else None,
                        claimed_at=claimed,
                    ))
                session.add_all(rows)
        worker = AuditOutboxRetentionWorker(
            sessions, delivered_retention_days=30, failed_retention_days=90,
            interval_seconds=3600, batch_size=1,
        )
        assert await worker.cleanup_once() == (1, 1)
        async with sessions() as session:
            remaining = list((await session.scalars(
                select(AuditNotificationOutbox).order_by(AuditNotificationOutbox.id)
            )).all())
            assert [row.status for row in remaining] == [
                "delivered", "failed", "pending", "processing"
            ]
            assert remaining[-1].claimed_at is not None
        assert worker.total_deleted_delivered == 1
        assert worker.total_deleted_failed == 1
        assert worker.last_run_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_outbox_retention_does_not_delete_active_or_unexpired_rows():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditOutboxRetentionWorker
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                entry = AuditLogEntry(guild_id=1, event_type="retention_test", details={})
                session.add(entry)
                await session.flush()
                session.add(AuditNotificationOutbox(
                    audit_log_entry_id=entry.id, guild_id=1, channel_id=123,
                    payload={}, status="delivered",
                    delivered_at=datetime.now(timezone.utc) - timedelta(days=2),
                    claimed_at=datetime.now(timezone.utc),
                ))
        worker = AuditOutboxRetentionWorker(sessions, delivered_retention_days=1)
        assert await worker.cleanup_once() == (0, 0)
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_failed_outbox_can_be_listed_and_manually_retried_with_audit_trail():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                ids = []
                for guild_id, status in [(10, "failed"), (10, "pending"), (20, "failed")]:
                    event = AuditLogEntry(guild_id=guild_id, event_type="delivery_test", details={})
                    session.add(event)
                    await session.flush()
                    row = AuditNotificationOutbox(
                        audit_log_entry_id=event.id, guild_id=guild_id, channel_id=777,
                        payload={"title": "private"}, status=status, attempts=3,
                        last_failure_category="forbidden" if status == "failed" else None,
                    )
                    session.add(row)
                    await session.flush()
                    ids.append(row.id)
        async with sessions() as session:
            service = AuditLogService(session)
            assert [r.id for r in await service.failed_notifications(10, 10)] == [ids[0]]
            result = await service.retry_failed_notification(10, ids[0], 999)
            assert result == {"outbox_id": ids[0], "channel_id": 777,
                              "previous_failure": "forbidden", "previous_attempts": 3}
        async with sessions() as session:
            row = await session.get(AuditNotificationOutbox, ids[0])
            assert row.status == "pending" and row.attempts == 0
            assert row.last_failure_category == "manual_retry"
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "audit_outbox_manual_retry"))
            assert event is not None and event.guild_id == 10 and event.actor_id == 999
            assert event.details["outbox_id"] == ids[0]
            assert await session.get(AuditNotificationOutbox, ids[2]) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_manual_retry_refuses_non_failed_claimed_or_cross_guild_rows():
    from datetime import datetime, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                ids = []
                for guild_id, status, claimed in [(10, "pending", None),
                        (10, "failed", datetime.now(timezone.utc)), (20, "failed", None)]:
                    event = AuditLogEntry(guild_id=guild_id, event_type="delivery_test", details={})
                    session.add(event)
                    await session.flush()
                    row = AuditNotificationOutbox(audit_log_entry_id=event.id, guild_id=guild_id,
                        channel_id=777, payload={}, status=status, claimed_at=claimed)
                    session.add(row)
                    await session.flush()
                    ids.append(row.id)
        async with sessions() as session:
            service = AuditLogService(session)
            assert await service.retry_failed_notification(10, ids[0], 999) is None
            assert await service.retry_failed_notification(10, ids[1], 999) is None
            assert await service.retry_failed_notification(10, ids[2], 999) is None
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_durable_worker_records_attempt_outcomes_and_retry_delay():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import DurableAuditNotificationWorker
    from calypsa.models import Base, AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                entry = AuditLogEntry(guild_id=1, event_type="attempt_test", details={})
                session.add(entry); await session.flush()
                row = AuditNotificationOutbox(audit_log_entry_id=entry.id, guild_id=1,
                    channel_id=123, payload={}, status="pending")
                session.add(row); await session.flush(); row_id = row.id
        client = discord.Client(intents=discord.Intents.none())
        worker = DurableAuditNotificationWorker(sessions, client, min_interval=0)
        claim = await worker._claim()
        assert claim is not None and claim[0] == row_id
        await worker._finish(row_id, "pending", "http_429", 1.25, attempt_number=claim[3])
        async with sessions() as session:
            attempt = await session.scalar(select(AuditNotificationAttempt).where(
                AuditNotificationAttempt.outbox_id == row_id))
            assert attempt.outcome == "retry_scheduled"
            assert attempt.failure_category == "http_429"
            assert attempt.retry_delay_seconds == 1.25
            assert attempt.finished_at is not None
        await client.close()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_outbox_diagnostics_are_guild_scoped_and_stats_aggregate_statuses():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                ids = []
                for gid, status, category in [(11, "failed", "forbidden"),
                                               (11, "delivered", None),
                                               (22, "failed", "timeout")]:
                    entry = AuditLogEntry(guild_id=gid, event_type="diagnostic_test", details={})
                    session.add(entry); await session.flush()
                    row = AuditNotificationOutbox(audit_log_entry_id=entry.id, guild_id=gid,
                        channel_id=456, payload={}, status=status, last_failure_category=category)
                    session.add(row); await session.flush(); ids.append(row.id)
                    if gid == 11 and status == "failed":
                        session.add(AuditNotificationAttempt(outbox_id=row.id, attempt_number=1,
                            outcome="failed", failure_category="forbidden"))
        async with sessions() as session:
            service = AuditLogService(session)
            detail = await service.notification_diagnostics(11, ids[0])
            assert detail is not None and detail["status"] == "failed"
            assert detail["history"][0]["failure_category"] == "forbidden"
            assert await service.notification_diagnostics(11, ids[2]) is None
            stats = await service.notification_statistics(11)
            assert stats["statuses"] == {"failed": 1, "delivered": 1}
            assert stats["failures"] == {"forbidden": 1}
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_notification_diagnostics_returns_only_the_newest_twenty_attempts():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import (
        Base, AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox,
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            entry = AuditLogEntry(guild_id=771, event_type="test", details={})
            session.add(entry)
            await session.flush()
            row = AuditNotificationOutbox(
                audit_log_entry_id=entry.id, guild_id=771, channel_id=555,
                payload={}, status="failed", attempts=25, last_failure_category="forbidden",
            )
            session.add(row)
            await session.flush()
            session.add_all([
                AuditNotificationAttempt(
                    outbox_id=row.id, attempt_number=number, outcome="failed",
                    failure_category="forbidden",
                )
                for number in range(1, 26)
            ])
            await session.commit()
            outbox_id = row.id

        async with sessions() as session:
            detail = await AuditLogService(session).notification_diagnostics(771, outbox_id)
        assert detail is not None
        assert set(detail) == {
            "outbox_id", "channel_id", "status", "attempts", "failure_category",
            "created_at", "available_at", "delivered_at", "history",
        }
        history = detail["history"]
        assert len(history) == 20
        assert [attempt["id"] for attempt in history] == sorted(
            (attempt["id"] for attempt in history), reverse=True,
        )
        assert [attempt["attempt_number"] for attempt in history] == list(range(25, 5, -1))
        assert set(history[0]) == {
            "id", "attempt_number", "outcome", "failure_category",
            "retry_delay_seconds", "started_at", "finished_at",
        }
        assert "payload" not in history[0]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_notification_statistics_include_reliability_signals_and_attempt_outcomes():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                entry = AuditLogEntry(guild_id=91, event_type="reliability_test", details={})
                session.add(entry); await session.flush()
                row = AuditNotificationOutbox(audit_log_entry_id=entry.id, guild_id=91,
                    channel_id=456, payload={}, status="failed", attempts=2, last_failure_category="forbidden")
                session.add(row); await session.flush()
                session.add_all([
                    AuditNotificationAttempt(outbox_id=row.id, attempt_number=1, outcome="retry_scheduled",
                        failure_category="http_429", retry_delay_seconds=2),
                    AuditNotificationAttempt(outbox_id=row.id, attempt_number=2, outcome="failed",
                        failure_category="forbidden")])
        from sqlalchemy import event
        statements = []
        def record_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)
        event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
        try:
            async with sessions() as session:
                stats = await AuditLogService(session).notification_statistics(91)
                assert stats["total"] == 1
                assert stats["failure_rate_percent"] == 100.0
                assert stats["attempts"] == {"retry_scheduled": 1, "failed": 1}
                assert "terminal_failures" in stats["alerts"]
                assert "elevated_failure_rate" not in stats["alerts"]
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", record_statement)
        # Status counts, failure categories, queue ages and attempt outcomes
        # are all read from one guild-scoped SQL snapshot.
        assert len(statements) == 1
        assert "union all" in statements[0].lower()
        assert statements[0].lower().count("min(case") == 2
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_notification_statistics_empty_guild_uses_one_statement_and_zero_defaults():
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    statements = []

    def record_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
        try:
            async with sessions() as session:
                stats = await AuditLogService(session).notification_statistics(999999)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", record_statement)

        assert len(statements) == 1
        assert stats["statuses"] == {}
        assert stats["failures"] == {}
        assert stats["attempts"] == {}
        assert stats["total"] == 0
        assert stats["failure_rate_percent"] == 0.0
        assert stats["pending_age_seconds"] is None
        assert stats["processing_age_seconds"] is None
        assert stats["alerts"] == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_configuration_is_audited_and_validated():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            settings = await AuditLogService(session).configure_reliability_alerts(
                501, 9001, True, 1200
            )
            assert settings.reliability_alerts_enabled is True
            assert settings.reliability_alert_cooldown_seconds == 1200
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 501,
                AuditLogEntry.event_type == "audit_reliability_alerts_configured",
            ))
            assert event is not None
            assert event.actor_id == 9001
            assert event.details == {"enabled": True, "cooldown_seconds": 1200}
            with pytest.raises(ValueError):
                await AuditLogService(session).configure_reliability_alerts(
                    501, 9001, True, 59
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_claim_deduplicates_and_records_delivery_state():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                session.add(GuildAuditSettings(
                    guild_id=502, enabled=True, log_channel_id=456,
                    reliability_alerts_enabled=True,
                    reliability_alert_cooldown_seconds=900,
                ))
                event = AuditLogEntry(guild_id=502, event_type="alert_test", details={})
                session.add(event)
                await session.flush()
                session.add(AuditNotificationOutbox(
                    audit_log_entry_id=event.id, guild_id=502, channel_id=456,
                    payload={}, status="failed", attempts=1,
                    last_failure_category="forbidden",
                ))
        async with sessions() as session:
            alert = await AuditLogService(session).claim_reliability_alert(502)
            assert alert is not None
            assert alert["channel_id"] == 456
            assert "terminal_failures" in alert["alerts"]
            first_claim = alert["claimed_at"]
        async with sessions() as session:
            assert await AuditLogService(session).claim_reliability_alert(502) is None
        # Simulate a worker whose 180-second lease expired and was reclaimed.
        from datetime import timedelta
        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 502)
            settings.reliability_alert_claimed_at = first_claim - timedelta(seconds=181)
            await session.commit()
        async with sessions() as session:
            retry = await AuditLogService(session).claim_reliability_alert(502)
            assert retry is not None
            second_claim = retry["claimed_at"]
            assert second_claim != first_claim
        # A late completion from the previous worker must not finish the new reservation.
        async with sessions() as session:
            await AuditLogService(session).finish_reliability_alert(
                502, delivered=True, expected_claimed_at=first_claim
            )
        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 502)
            assert settings.reliability_alert_status == "sending"
            stored_claim = settings.reliability_alert_claimed_at
            if stored_claim.tzinfo is None:
                from datetime import timezone
                stored_claim = stored_claim.replace(tzinfo=timezone.utc)
            assert stored_claim == second_claim
            await AuditLogService(session).finish_reliability_alert(
                502, delivered=False, expected_claimed_at=second_claim
            )
        async with sessions() as session:
            retry_again = await AuditLogService(session).claim_reliability_alert(502)
            assert retry_again is not None
            final_claim = retry_again["claimed_at"]
        async with sessions() as session:
            await AuditLogService(session).finish_reliability_alert(
                502, delivered=True, expected_claimed_at=final_claim
            )
        async with sessions() as session:
            assert await AuditLogService(session).claim_reliability_alert(502) is None
            settings = await session.get(GuildAuditSettings, 502)
            assert settings.reliability_alert_status == "sent"
            assert settings.reliability_alert_sent_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_reservation_diagnostics_reports_active_expired_and_missing():
    from datetime import datetime, timedelta, timezone
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import GuildAuditSettings

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    active = GuildAuditSettings(
        guild_id=701, reliability_alert_status="sending",
        reliability_alert_claimed_at=now - timedelta(seconds=45),
    )
    expired = GuildAuditSettings(
        guild_id=702, reliability_alert_status="sending",
        reliability_alert_claimed_at=now - timedelta(seconds=181),
    )
    idle = GuildAuditSettings(guild_id=703, reliability_alert_status="idle")

    assert AuditLogService.reliability_alert_reservation_diagnostics(active, now=now) == {
        "state": "active", "age_seconds": 45, "lease_seconds": 180,
    }
    assert AuditLogService.reliability_alert_reservation_diagnostics(expired, now=now) == {
        "state": "expired — reclaim eligible", "age_seconds": 181, "lease_seconds": 180,
    }
    assert AuditLogService.reliability_alert_reservation_diagnostics(idle, now=now) == {
        "state": "not reserved", "age_seconds": None, "lease_seconds": 180,
    }
    assert AuditLogService.reliability_alert_reservation_diagnostics(None, now=now)["state"] == "not reserved"

@pytest.mark.asyncio
async def test_reliability_alert_reservation_diagnostics_lease_boundary_and_naive_timestamp():
    from datetime import datetime, timedelta, timezone
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import GuildAuditSettings

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    just_active = GuildAuditSettings(
        guild_id=914, reliability_alert_status="sending",
        reliability_alert_claimed_at=(now - timedelta(seconds=179, milliseconds=999)).replace(tzinfo=None),
    )
    exact_boundary = GuildAuditSettings(
        guild_id=915, reliability_alert_status="sending",
        reliability_alert_claimed_at=(now - timedelta(seconds=180)).replace(tzinfo=None),
    )

    assert AuditLogService.reliability_alert_reservation_diagnostics(just_active, now=now) == {
        "state": "active", "age_seconds": 179, "lease_seconds": 180,
    }
    assert AuditLogService.reliability_alert_reservation_diagnostics(exact_boundary, now=now) == {
        "state": "expired — reclaim eligible", "age_seconds": 180, "lease_seconds": 180,
    }


@pytest.mark.asyncio
async def test_reliability_alert_cooldown_allows_changed_fingerprint_immediately(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    alert_sets = [["terminal_failures"]]

    async def fake_statistics(self, guild_id):
        return {"alerts": list(alert_sets[0]), "failure_rate_percent": 10.0}

    monkeypatch.setattr(AuditLogService, "notification_statistics", fake_statistics)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=880, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
                reliability_alert_fingerprint="terminal_failures",
                reliability_alert_status="sent",
                reliability_alert_sent_at=now - timedelta(seconds=30),
            ))
            await session.commit()

        async with sessions() as session:
            # Same active signal remains suppressed inside the configured cooldown.
            assert await AuditLogService(session).claim_reliability_alert(880) is None

        # A materially different signal fingerprint bypasses cooldown immediately.
        alert_sets[0] = ["pending_backlog", "terminal_failures"]
        async with sessions() as session:
            alert = await AuditLogService(session).claim_reliability_alert(880)
            assert alert is not None
            assert set(alert["alerts"]) == {"pending_backlog", "terminal_failures"}
            assert alert["claimed_at"] is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_rearms_after_all_signals_clear(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    alert_sets = [[]]

    async def fake_statistics(self, guild_id):
        return {"alerts": list(alert_sets[0]), "failure_rate_percent": 0.0}

    monkeypatch.setattr(AuditLogService, "notification_statistics", fake_statistics)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=881, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
                reliability_alert_fingerprint="terminal_failures",
                reliability_alert_status="sent",
                reliability_alert_sent_at=now - timedelta(seconds=30),
            ))
            await session.commit()

        # A fully recovered signal set clears the old fingerprint and sent state.
        async with sessions() as session:
            assert await AuditLogService(session).claim_reliability_alert(881) is None
        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 881)
            assert settings.reliability_alert_fingerprint is None
            assert settings.reliability_alert_status == "idle"
            assert settings.reliability_alert_claimed_at is None

        # The same signal can notify again if it reappears inside the old cooldown.
        alert_sets[0] = ["terminal_failures"]
        async with sessions() as session:
            alert = await AuditLogService(session).claim_reliability_alert(881)
            assert alert is not None
            assert alert["alerts"] == ["terminal_failures"]
            assert alert["claimed_at"] is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_reconfiguration_resets_delivery_state_and_disables_claims(monkeypatch):
    from datetime import datetime, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def unexpected_statistics(self, guild_id):
        raise AssertionError("Disabled reliability alerts must not calculate statistics")

    monkeypatch.setattr(AuditLogService, "notification_statistics", unexpected_statistics)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=882, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
                reliability_alert_fingerprint="terminal_failures",
                reliability_alert_status="sending",
                reliability_alert_claimed_at=datetime.now(timezone.utc),
                reliability_alert_sent_at=datetime.now(timezone.utc),
            ))
            await session.commit()

        async with sessions() as session:
            settings = await AuditLogService(session).configure_reliability_alerts(
                882, 9002, False, 300
            )
            assert settings.reliability_alerts_enabled is False
            assert settings.reliability_alert_cooldown_seconds == 300
            assert settings.reliability_alert_fingerprint is None
            assert settings.reliability_alert_status == "idle"
            assert settings.reliability_alert_claimed_at is None
            assert settings.reliability_alert_sent_at is None

        async with sessions() as session:
            assert await AuditLogService(session).claim_reliability_alert(882) is None
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 882,
                AuditLogEntry.event_type == "audit_reliability_alerts_configured",
            ).order_by(AuditLogEntry.id.desc()))
            assert event is not None
            assert event.actor_id == 9002
            assert event.details == {"enabled": False, "cooldown_seconds": 300}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_late_reliability_alert_worker_cannot_finish_after_reconfiguration():
    from datetime import datetime, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    old_claim = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=883, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
                reliability_alert_fingerprint="terminal_failures",
                reliability_alert_status="sending",
                reliability_alert_claimed_at=old_claim,
            ))
            await session.commit()

        async with sessions() as session:
            await AuditLogService(session).configure_reliability_alerts(
                883, 9003, False, 600
            )

        # A Discord send that completes after the operator disables alerts is stale.
        async with sessions() as session:
            await AuditLogService(session).finish_reliability_alert(
                883, delivered=True, expected_claimed_at=old_claim
            )

        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 883)
            assert settings.reliability_alerts_enabled is False
            assert settings.reliability_alert_cooldown_seconds == 600
            assert settings.reliability_alert_fingerprint is None
            assert settings.reliability_alert_status == "idle"
            assert settings.reliability_alert_claimed_at is None
            assert settings.reliability_alert_sent_at is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_claim_requires_enabled_audit_destination(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def unexpected_statistics(self, guild_id):
        raise AssertionError("Alerts without an enabled audit destination must not calculate statistics")

    monkeypatch.setattr(AuditLogService, "notification_statistics", unexpected_statistics)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                GuildAuditSettings(
                    guild_id=884, enabled=False, log_channel_id=456,
                    reliability_alerts_enabled=True,
                    reliability_alert_status="idle",
                ),
                GuildAuditSettings(
                    guild_id=885, enabled=True, log_channel_id=None,
                    reliability_alerts_enabled=True,
                    reliability_alert_status="idle",
                ),
            ])
            await session.commit()

        async with sessions() as session:
            service = AuditLogService(session)
            # Missing settings, disabled audit logging, and a missing destination
            # must all short-circuit before expensive statistics or reservation.
            assert await service.claim_reliability_alert(883) is None
            assert await service.claim_reliability_alert(884) is None
            assert await service.claim_reliability_alert(885) is None

        async with sessions() as session:
            for guild_id in (884, 885):
                settings = await session.get(GuildAuditSettings, guild_id)
                assert settings.reliability_alert_status == "idle"
                assert settings.reliability_alert_claimed_at is None
                assert settings.reliability_alert_fingerprint is None
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_reliability_alert_claim_reclaims_at_exact_lease_boundary(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=886, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
                reliability_alert_fingerprint="terminal_failures",
                reliability_alert_status="sending",
                reliability_alert_claimed_at=datetime.now(timezone.utc) - timedelta(seconds=179),
            ))
            await session.commit()

        async def fake_statistics(self, guild_id):
            assert guild_id == 886
            return {"alerts": ["terminal_failures"], "statuses": {"failed": 1}}

        monkeypatch.setattr(AuditLogService, "notification_statistics", fake_statistics)

        # A reservation younger than the 180-second lease remains owned.
        async with sessions() as session:
            assert await AuditLogService(session).claim_reliability_alert(886) is None

        # At the exact lease boundary, the next normal claim may reclaim it.
        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 886)
            settings.reliability_alert_claimed_at = datetime.now(timezone.utc) - timedelta(seconds=180)
            await session.commit()

        async with sessions() as session:
            reclaimed = await AuditLogService(session).claim_reliability_alert(886)
            assert reclaimed is not None
            assert reclaimed["channel_id"] == 456
            assert reclaimed["alerts"] == ["terminal_failures"]

        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 886)
            assert settings.reliability_alert_status == "sending"
            assert settings.reliability_alert_claimed_at is not None
            assert settings.reliability_alert_fingerprint == "terminal_failures"
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_notification_reliability_signal_thresholds_are_guild_scoped():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            async with session.begin():
                # Guild 887 remains below both age thresholds.
                pending_entry = AuditLogEntry(guild_id=887, event_type="pending_below", details={})
                processing_entry = AuditLogEntry(guild_id=887, event_type="processing_below", details={})
                session.add_all([pending_entry, processing_entry])
                await session.flush()
                session.add_all([
                    AuditNotificationOutbox(
                        audit_log_entry_id=pending_entry.id, guild_id=887, channel_id=456,
                        payload={}, status="pending", created_at=now - timedelta(seconds=50),
                    ),
                    AuditNotificationOutbox(
                        audit_log_entry_id=processing_entry.id, guild_id=887, channel_id=456,
                        payload={}, status="processing", claimed_at=now - timedelta(seconds=110),
                    ),
                ])

                # Guild 888 crosses both age thresholds.
                pending_entry = AuditLogEntry(guild_id=888, event_type="pending_over", details={})
                processing_entry = AuditLogEntry(guild_id=888, event_type="processing_over", details={})
                session.add_all([pending_entry, processing_entry])
                await session.flush()
                session.add_all([
                    AuditNotificationOutbox(
                        audit_log_entry_id=pending_entry.id, guild_id=888, channel_id=456,
                        payload={}, status="pending", created_at=now - timedelta(seconds=65),
                    ),
                    AuditNotificationOutbox(
                        audit_log_entry_id=processing_entry.id, guild_id=888, channel_id=456,
                        payload={}, status="processing", claimed_at=now - timedelta(seconds=125),
                    ),
                ])

                # Exactly one terminal failure among twenty notifications is 5%.
                for index in range(20):
                    entry = AuditLogEntry(guild_id=889, event_type=f"rate_{index}", details={})
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=889, channel_id=456,
                        payload={}, status="failed" if index == 0 else "delivered",
                        last_failure_category="forbidden" if index == 0 else None,
                    ))

        async with sessions() as session:
            service = AuditLogService(session)
            below = await service.notification_statistics(887)
            above = await service.notification_statistics(888)
            rate = await service.notification_statistics(889)

        assert "pending_backlog" not in below["alerts"]
        assert "stalled_processing" not in below["alerts"]
        assert "pending_backlog" in above["alerts"]
        assert "stalled_processing" in above["alerts"]
        assert above["total"] == 2
        assert "pending_backlog" not in below["alerts"]
        assert rate["total"] == 20
        assert rate["failure_rate_percent"] == 5.0
        assert "terminal_failures" in rate["alerts"]
        assert "elevated_failure_rate" in rate["alerts"]
        assert "elevated_failure_rate" not in below["alerts"]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_notification_statistics_bound_failure_categories_and_scope_attempts():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            async with session.begin():
                # Twelve failure categories with distinct counts make the top-ten
                # ordering deterministic and prove the diagnostic result is bounded.
                for category_index in range(12):
                    for attempt_index in range(category_index + 1):
                        entry = AuditLogEntry(
                            guild_id=890, event_type=f"failure_{category_index}_{attempt_index}", details={}
                        )
                        session.add(entry)
                        await session.flush()
                        row = AuditNotificationOutbox(
                            audit_log_entry_id=entry.id, guild_id=890, channel_id=456,
                            payload={}, status="failed",
                            last_failure_category=f"category_{category_index:02d}",
                        )
                        session.add(row)
                        await session.flush()
                        if attempt_index == 0:
                            session.add(AuditNotificationAttempt(
                                outbox_id=row.id, attempt_number=1, outcome="failed",
                                failure_category=f"category_{category_index:02d}",
                            ))

                # Another guild's attempts must not leak into guild 890's totals.
                other_entry = AuditLogEntry(guild_id=891, event_type="other_guild", details={})
                session.add(other_entry)
                await session.flush()
                other_row = AuditNotificationOutbox(
                    audit_log_entry_id=other_entry.id, guild_id=891, channel_id=456,
                    payload={}, status="delivered",
                )
                session.add(other_row)
                await session.flush()
                session.add_all([
                    AuditNotificationAttempt(
                        outbox_id=other_row.id, attempt_number=index + 1, outcome="delivered"
                    )
                    for index in range(4)
                ])

        async with sessions() as session:
            stats = await AuditLogService(session).notification_statistics(890)

        assert stats["total"] == sum(range(1, 13))
        assert len(stats["failures"]) == 10
        assert list(stats["failures"].items()) == [
            (f"category_{index:02d}", index + 1) for index in range(11, 1, -1)
        ]
        assert stats["attempts"] == {"failed": 12}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_notification_statistics_failure_category_ties_are_deterministic():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                for category in ("zeta", "beta", "gamma", "alpha"):
                    entry = AuditLogEntry(guild_id=892, event_type=category, details={})
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=892, channel_id=456,
                        payload={}, status="failed", last_failure_category=category,
                    ))
        async with sessions() as session:
            stats = await AuditLogService(session).notification_statistics(892)
        assert list(stats["failures"].items()) == [
            ("alpha", 1), ("beta", 1), ("gamma", 1), ("zeta", 1),
        ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_notification_statistics_returns_zeroed_snapshot_for_empty_guild():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox, AuditNotificationAttempt

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        # Populate a different guild to prove an empty guild never inherits global totals.
        async with sessions() as session:
            async with session.begin():
                entry = AuditLogEntry(guild_id=894, event_type="other_guild", details={})
                session.add(entry)
                await session.flush()
                row = AuditNotificationOutbox(
                    audit_log_entry_id=entry.id, guild_id=894, channel_id=456,
                    payload={}, status="failed", last_failure_category="forbidden",
                )
                session.add(row)
                await session.flush()
                session.add(AuditNotificationAttempt(
                    outbox_id=row.id, attempt_number=1, outcome="failed", failure_category="forbidden",
                ))
        async with sessions() as session:
            stats = await AuditLogService(session).notification_statistics(893)
        assert stats == {
            "statuses": {}, "failures": {}, "attempts": {}, "total": 0,
            "failure_rate_percent": 0.0, "pending_age_seconds": None,
            "processing_age_seconds": None, "alerts": [],
        }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_notification_statistics_reports_oldest_queue_ages_without_negative_values():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                for guild_id, pending_ages, processing_ages in (
                    (895, (75, 20), (135, 30)),
                    (896, (-30,), (-45,)),
                ):
                    for index, age in enumerate(pending_ages):
                        entry = AuditLogEntry(guild_id=guild_id, event_type=f"pending_{index}", details={})
                        session.add(entry)
                        await session.flush()
                        session.add(AuditNotificationOutbox(
                            audit_log_entry_id=entry.id, guild_id=guild_id, channel_id=456,
                            payload={}, status="pending", created_at=now - timedelta(seconds=age),
                        ))
                    for index, age in enumerate(processing_ages):
                        entry = AuditLogEntry(guild_id=guild_id, event_type=f"processing_{index}", details={})
                        session.add(entry)
                        await session.flush()
                        session.add(AuditNotificationOutbox(
                            audit_log_entry_id=entry.id, guild_id=guild_id, channel_id=456,
                            payload={}, status="processing", claimed_at=now - timedelta(seconds=age),
                        ))
        async with sessions() as session:
            older = await AuditLogService(session).notification_statistics(895)
            future = await AuditLogService(session).notification_statistics(896)

        assert older["pending_age_seconds"] >= 75
        assert older["processing_age_seconds"] >= 135
        assert future["pending_age_seconds"] == 0
        assert future["processing_age_seconds"] == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_elevated_failure_rate_requires_minimum_sample_and_five_percent():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                # 1/19 exceeds 5%, but must not alert below the 20-row sample minimum.
                # 1/21 is below 5%, and 1/20 is exactly the inclusive threshold.
                for guild_id, total, failed in ((897, 19, 1), (898, 21, 1), (899, 20, 1)):
                    for index in range(total):
                        entry = AuditLogEntry(
                            guild_id=guild_id, event_type=f"delivery_{index}", details={}
                        )
                        session.add(entry)
                        await session.flush()
                        session.add(AuditNotificationOutbox(
                            audit_log_entry_id=entry.id, guild_id=guild_id, channel_id=456,
                            payload={}, status="failed" if index < failed else "delivered",
                            last_failure_category="forbidden" if index < failed else None,
                        ))
        async with sessions() as session:
            insufficient = await AuditLogService(session).notification_statistics(897)
            below = await AuditLogService(session).notification_statistics(898)
            boundary = await AuditLogService(session).notification_statistics(899)

        assert insufficient["failure_rate_percent"] > 5.0
        assert "elevated_failure_rate" not in insufficient["alerts"]
        assert below["failure_rate_percent"] < 5.0
        assert "elevated_failure_rate" not in below["alerts"]
        assert boundary["failure_rate_percent"] == 5.0
        assert "elevated_failure_rate" in boundary["alerts"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_queue_age_alerts_use_inclusive_thresholds():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                # Keep the below-threshold timestamps far enough from the boundary
                # that normal test execution time cannot move them into the alert window.
                cases = (
                    (900, "pending", 55),
                    (901, "pending", 65),
                    (902, "processing", 115),
                    (903, "processing", 125),
                )
                for guild_id, status, age in cases:
                    entry = AuditLogEntry(
                        guild_id=guild_id, event_type=f"{status}_age", details={}
                    )
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=guild_id, channel_id=456,
                        payload={}, status=status,
                        created_at=now - timedelta(seconds=age) if status == "pending" else now,
                        claimed_at=now - timedelta(seconds=age) if status == "processing" else None,
                    ))
        async with sessions() as session:
            pending_below = await AuditLogService(session).notification_statistics(900)
            pending_above = await AuditLogService(session).notification_statistics(901)
            processing_below = await AuditLogService(session).notification_statistics(902)
            processing_above = await AuditLogService(session).notification_statistics(903)

        assert "pending_backlog" not in pending_below["alerts"]
        assert "pending_backlog" in pending_above["alerts"]
        assert "stalled_processing" not in processing_below["alerts"]
        assert "stalled_processing" in processing_above["alerts"]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_reliability_queue_age_alerts_activate_at_exact_thresholds(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import calypsa.audit_logging as audit_logging_module
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    fixed_now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(audit_logging_module, "datetime", FixedDateTime)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                for guild_id, status, age in (
                    (904, "pending", 60),
                    (905, "processing", 120),
                ):
                    entry = AuditLogEntry(
                        guild_id=guild_id, event_type=f"{status}_exact_boundary", details={}
                    )
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=guild_id, channel_id=456,
                        payload={}, status=status,
                        created_at=fixed_now - timedelta(seconds=age) if status == "pending" else fixed_now,
                        claimed_at=fixed_now - timedelta(seconds=age) if status == "processing" else None,
                    ))
        async with sessions() as session:
            pending = await AuditLogService(session).notification_statistics(904)
            processing = await AuditLogService(session).notification_statistics(905)

        assert pending["pending_age_seconds"] == 60
        assert "pending_backlog" in pending["alerts"]
        assert processing["processing_age_seconds"] == 120
        assert "stalled_processing" in processing["alerts"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_queue_age_alerts_do_not_round_up_fractional_seconds(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import calypsa.audit_logging as audit_logging_module
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    fixed_now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(audit_logging_module, "datetime", FixedDateTime)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                for guild_id, status, age in (
                    (906, "pending", 59.999),
                    (907, "processing", 119.999),
                ):
                    entry = AuditLogEntry(
                        guild_id=guild_id, event_type=f"{status}_fractional_boundary", details={}
                    )
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=guild_id, channel_id=456,
                        payload={}, status=status,
                        created_at=fixed_now - timedelta(seconds=age) if status == "pending" else fixed_now,
                        claimed_at=fixed_now - timedelta(seconds=age) if status == "processing" else None,
                    ))
        async with sessions() as session:
            pending = await AuditLogService(session).notification_statistics(906)
            processing = await AuditLogService(session).notification_statistics(907)

        assert pending["pending_age_seconds"] == 59
        assert "pending_backlog" not in pending["alerts"]
        assert processing["processing_age_seconds"] == 119
        assert "stalled_processing" not in processing["alerts"]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_notification_statistics_excludes_uncategorized_failures_from_category_breakdown():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                for index, category in enumerate(("http_503", None, "timeout")):
                    entry = AuditLogEntry(
                        guild_id=908, event_type=f"failed_delivery_{index}", details={}
                    )
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=908, channel_id=456,
                        payload={}, status="failed", last_failure_category=category,
                    ))
        async with sessions() as session:
            stats = await AuditLogService(session).notification_statistics(908)

        assert stats["statuses"] == {"failed": 3}
        assert stats["total"] == 3
        assert stats["failure_rate_percent"] == 100.0
        assert stats["failures"] == {"http_503": 1, "timeout": 1}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_fingerprint_is_independent_of_signal_order(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    snapshots = iter((
        {"alerts": ["pending_backlog", "terminal_failures"]},
        {"alerts": ["terminal_failures", "pending_backlog"]},
    ))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=910, log_channel_id=456, enabled=True,
                reliability_alerts_enabled=True, reliability_alert_cooldown_seconds=900,
            ))
            await session.commit()
            service = AuditLogService(session)

            async def statistics(_guild_id):
                return next(snapshots)

            monkeypatch.setattr(service, "notification_statistics", statistics)
            first = await service.claim_reliability_alert(910)
            assert first is not None
            assert first["alerts"] == ["pending_backlog", "terminal_failures"]
            await service.finish_reliability_alert(
                910, delivered=True, expected_claimed_at=first["claimed_at"]
            )

            # Reordered signals represent the same active conditions and must
            # not bypass the cooldown by producing a different fingerprint.
            second = await service.claim_reliability_alert(910)
            assert second is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reliability_alert_cooldown_expires_at_exact_boundary(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    now = datetime.now(timezone.utc)

    async def fake_statistics(_self, _guild_id):
        return {"alerts": ["terminal_failures"]}

    monkeypatch.setattr(AuditLogService, "notification_statistics", fake_statistics)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=911, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
                reliability_alert_fingerprint="terminal_failures",
                reliability_alert_status="sent",
                reliability_alert_sent_at=now - timedelta(seconds=900),
            ))
            await session.commit()
        async with sessions() as session:
            # The cooldown is inclusive: exactly 900 seconds permits a new claim.
            claim = await AuditLogService(session).claim_reliability_alert(911)
            assert claim is not None
            assert claim["alerts"] == ["terminal_failures"]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_failed_reliability_alert_delivery_can_retry_without_cooldown(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    async def fake_statistics(_self, _guild_id):
        return {"alerts": ["terminal_failures"]}

    monkeypatch.setattr(AuditLogService, "notification_statistics", fake_statistics)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=912, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_cooldown_seconds=900,
            ))
            await session.commit()

        async with sessions() as session:
            service = AuditLogService(session)
            first = await service.claim_reliability_alert(912)
            assert first is not None
            await service.finish_reliability_alert(
                912, delivered=False, expected_claimed_at=first["claimed_at"]
            )

        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 912)
            assert settings is not None
            assert settings.reliability_alert_status == "idle"
            assert settings.reliability_alert_claimed_at is None
            assert settings.reliability_alert_sent_at is None

            # A failed delivery must not start the successful-send cooldown.
            retry = await AuditLogService(session).claim_reliability_alert(912)
            assert retry is not None
            assert retry["alerts"] == ["terminal_failures"]
            assert retry["claimed_at"] > first["claimed_at"]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_stale_reliability_alert_worker_cannot_finish_newer_claim():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import Base, GuildAuditSettings

    now = datetime.now(timezone.utc)
    newer_claim = now - timedelta(seconds=5)
    stale_claim = now - timedelta(seconds=30)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(GuildAuditSettings(
                guild_id=913, enabled=True, log_channel_id=456,
                reliability_alerts_enabled=True,
                reliability_alert_status="sending",
                reliability_alert_claimed_at=newer_claim,
                reliability_alert_fingerprint="terminal_failures",
            ))
            await session.commit()

        async with sessions() as session:
            await AuditLogService(session).finish_reliability_alert(
                913, delivered=True, expected_claimed_at=stale_claim,
            )

        async with sessions() as session:
            settings = await session.get(GuildAuditSettings, 913)
            assert settings is not None
            assert settings.reliability_alert_status == "sending"
            assert settings.reliability_alert_claimed_at == newer_claim.replace(tzinfo=None)
            assert settings.reliability_alert_sent_at is None
            assert settings.reliability_alert_fingerprint == "terminal_failures"
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_reliability_alert_reservation_diagnostics_clamps_future_claim_age_to_zero():
    from datetime import datetime, timedelta, timezone
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import GuildAuditSettings

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    future_claim = GuildAuditSettings(
        guild_id=916, reliability_alert_status="sending",
        reliability_alert_claimed_at=now + timedelta(seconds=30),
    )
    missing_claim = GuildAuditSettings(
        guild_id=917, reliability_alert_status="sending",
        reliability_alert_claimed_at=None,
    )

    # Clock skew or a future-dated persisted value must never produce a
    # negative age or make a fresh reservation look expired.
    assert AuditLogService.reliability_alert_reservation_diagnostics(future_claim, now=now) == {
        "state": "active", "age_seconds": 0, "lease_seconds": 180,
    }
    assert AuditLogService.reliability_alert_reservation_diagnostics(missing_claim, now=now) == {
        "state": "not reserved", "age_seconds": None, "lease_seconds": 180,
    }

@pytest.mark.asyncio
async def test_reliability_alert_reservation_diagnostics_compares_offset_aware_timestamps_by_instant():
    from datetime import datetime, timedelta, timezone
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import GuildAuditSettings

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    # 17:00 at UTC+05:00 is the same instant as 12:00 UTC.
    claimed_at = (now - timedelta(seconds=180)).astimezone(timezone(timedelta(hours=5)))
    reservation = GuildAuditSettings(
        guild_id=918, reliability_alert_status="sending",
        reliability_alert_claimed_at=claimed_at,
    )

    assert AuditLogService.reliability_alert_reservation_diagnostics(reservation, now=now) == {
        "state": "expired — reclaim eligible", "age_seconds": 180, "lease_seconds": 180,
    }

@pytest.mark.asyncio
async def test_reliability_alert_reservation_diagnostics_offset_timestamp_below_lease_boundary():
    from datetime import datetime, timedelta, timezone
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import GuildAuditSettings

    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    # A UTC-07:00 wall-clock value representing 179.999 seconds of age
    # must remain active after conversion to the same absolute timeline.
    claimed_at = (now - timedelta(seconds=179, milliseconds=999)).astimezone(timezone(timedelta(hours=-7)))
    reservation = GuildAuditSettings(
        guild_id=919, reliability_alert_status="sending",
        reliability_alert_claimed_at=claimed_at,
    )

    assert AuditLogService.reliability_alert_reservation_diagnostics(reservation, now=now) == {
        "state": "active", "age_seconds": 179, "lease_seconds": 180,
    }


@pytest.mark.asyncio
async def test_audit_history_can_be_retrieved_by_guild_scoped_moderation_case():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import AuditLogEntry, Base, ModerationCase

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                first_case = ModerationCase(
                    guild_id=920, case_number=7, target_user_id=2001,
                    moderator_user_id=1001, action="timeout", reason="Repeated spam",
                    status="completed",
                )
                other_guild_case = ModerationCase(
                    guild_id=921, case_number=7, target_user_id=2002,
                    moderator_user_id=1002, action="ban", reason="Abuse", status="completed",
                )
                session.add_all([first_case, other_guild_case])
                await session.flush()
                session.add_all([
                    AuditLogEntry(
                        guild_id=920, event_type="moderation_action", actor_id=1001,
                        target_id=2001, moderation_case_id=first_case.id,
                        details={"case_number": 7, "status": "completed"},
                    ),
                    AuditLogEntry(
                        guild_id=921, event_type="moderation_action", actor_id=1002,
                        target_id=2002, moderation_case_id=other_guild_case.id,
                        details={"case_number": 7, "status": "completed"},
                    ),
                    AuditLogEntry(
                        guild_id=920, event_type="member_join", target_id=2003, details={},
                    ),
                ])
        async with sessions() as session:
            entries = await AuditLogService(session).recent_for_case(920, 7)
            assert len(entries) == 1
            assert entries[0].guild_id == 920
            assert entries[0].moderation_case_id is not None
            assert entries[0].target_id == 2001
            assert await AuditLogService(session).recent_for_case(920, 8) == []
            with pytest.raises(ValueError):
                await AuditLogService(session).recent_for_case(920, 7, 0)
            with pytest.raises(ValueError):
                await AuditLogService(session).recent_for_case(920, 0)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_csv_export_is_guild_scoped_time_bounded_and_row_limited():
    import csv
    import io
    import json
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import AuditLogEntry, Base, ModerationCase

    now = datetime.now(timezone.utc)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(ModerationCase(
                id=7, guild_id=922, case_number=7, target_user_id=2001,
                moderator_user_id=1001, action="timeout", reason="test export",
                status="completed",
            ))
            await session.flush()
            session.add_all([
                AuditLogEntry(
                    guild_id=922, event_type="moderation_action", actor_id=1001,
                    target_id=2001, moderation_case_id=7,
                    details={"case_number": 7, "action": "timeout"},
                    created_at=now - timedelta(minutes=1),
                ),
                AuditLogEntry(
                    guild_id=922, event_type="member_join", target_id=2002,
                    details={"source": "invite"}, created_at=now - timedelta(minutes=2),
                ),
                AuditLogEntry(
                    guild_id=922, event_type="member_leave", target_id=2003,
                    details={}, created_at=now - timedelta(minutes=3),
                ),
                AuditLogEntry(
                    guild_id=922, event_type="message_delete", target_id=2004,
                    details={}, created_at=now - timedelta(days=8),
                ),
                AuditLogEntry(
                    guild_id=923, event_type="member_join", target_id=3001,
                    details={}, created_at=now - timedelta(minutes=1),
                ),
            ])
            await session.commit()
        async with sessions() as session:
            payload, count, truncated = await AuditLogService(session).export_csv(
                922, days=7, limit=2,
            )
            assert count == 2
            assert truncated is True
            rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8"))))
            assert len(rows) == 2
            assert {int(row["guild_id"]) for row in rows} == {922}
            assert [row["event_type"] for row in rows] == ["moderation_action", "member_join"]
            assert rows[0]["moderation_case_id"] == "7"
            assert rows[0]["resource_type"] == ""
            assert rows[0]["resource_id"] == ""
            assert json.loads(rows[0]["details"]) == {"action": "timeout", "case_number": 7}
            with pytest.raises(ValueError):
                await AuditLogService(session).export_csv(922, days=0)
            with pytest.raises(ValueError):
                await AuditLogService(session).export_csv(922, limit=1001)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_history_retention_respects_guild_policy_and_active_delivery():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditOutboxRetentionWorker
    from calypsa.models import (
        AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox,
        Base, GuildAuditSettings,
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                session.add_all([
                    GuildAuditSettings(guild_id=930, audit_history_retention_days=30),
                    GuildAuditSettings(guild_id=931, audit_history_retention_days=0),
                ])
                expired = AuditLogEntry(
                    guild_id=930, event_type="expired", details={},
                    created_at=now - timedelta(days=40),
                )
                pending_entry = AuditLogEntry(
                    guild_id=930, event_type="pending", details={},
                    created_at=now - timedelta(days=50),
                )
                processing_entry = AuditLogEntry(
                    guild_id=930, event_type="processing", details={},
                    created_at=now - timedelta(days=50),
                )
                delivered_entry = AuditLogEntry(
                    guild_id=930, event_type="delivered", details={},
                    created_at=now - timedelta(days=40),
                )
                disabled_entry = AuditLogEntry(
                    guild_id=931, event_type="retention_disabled", details={},
                    created_at=now - timedelta(days=40),
                )
                default_entry = AuditLogEntry(
                    guild_id=932, event_type="default_retention", details={},
                    created_at=now - timedelta(days=366),
                )
                session.add_all([expired, pending_entry, processing_entry, delivered_entry, disabled_entry, default_entry])
                await session.flush()
                pending = AuditNotificationOutbox(
                    audit_log_entry_id=pending_entry.id, guild_id=930, channel_id=44,
                    payload={}, status="pending", created_at=now - timedelta(days=50),
                )
                processing = AuditNotificationOutbox(
                    audit_log_entry_id=processing_entry.id, guild_id=930, channel_id=44,
                    payload={}, status="processing", claimed_at=now - timedelta(minutes=1),
                    created_at=now - timedelta(days=50),
                )
                delivered = AuditNotificationOutbox(
                    audit_log_entry_id=delivered_entry.id, guild_id=930, channel_id=44,
                    payload={}, status="delivered", created_at=now - timedelta(days=40),
                    delivered_at=now - timedelta(days=10),
                )
                session.add_all([pending, processing, delivered])
                await session.flush()
                session.add(AuditNotificationAttempt(
                    outbox_id=delivered.id, attempt_number=1, outcome="delivered",
                ))
        worker = AuditOutboxRetentionWorker(
            sessions, delivered_retention_days=30, failed_retention_days=90,
            interval_seconds=3600, batch_size=10, history_default_retention_days=365,
        )
        assert await worker.cleanup_once() == (0, 0)
        assert worker.last_deleted_history == 3
        async with sessions() as session:
            remaining = list((await session.scalars(
                select(AuditLogEntry).order_by(AuditLogEntry.guild_id, AuditLogEntry.event_type)
            )).all())
            assert {(row.guild_id, row.event_type) for row in remaining} == {
                (930, "pending"), (930, "processing"), (931, "retention_disabled"),
            }
            outbox = list((await session.scalars(select(AuditNotificationOutbox))).all())
            assert {row.status for row in outbox} == {"pending", "processing"}
            attempts = list((await session.scalars(select(AuditNotificationAttempt))).all())
            assert attempts == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_history_retention_configuration_is_validated_and_audited():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import AuditLogEntry, Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            settings = await AuditLogService(session).configure_history_retention(933, 7001, 90)
            assert settings.audit_history_retention_days == 90
            with pytest.raises(ValueError):
                await AuditLogService(session).configure_history_retention(933, 7001, 10)
            disabled = await AuditLogService(session).configure_history_retention(933, 7001, 0)
            assert disabled.audit_history_retention_days == 0
            entries = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 933,
                    AuditLogEntry.event_type == "audit_history_retention_configured",
                ).order_by(AuditLogEntry.id)
            )).all())
            assert [entry.actor_id for entry in entries] == [7001, 7001]
            assert [entry.details["retention_days"] for entry in entries] == [90, 0]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_history_can_be_retrieved_by_guild_scoped_discord_resource():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import AuditLogEntry, Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                AuditLogEntry(
                    guild_id=940, event_type="channel_lock", channel_id=880,
                    resource_type="discord_channel", resource_id=880, details={},
                ),
                AuditLogEntry(
                    guild_id=940, event_type="channel_unlock", channel_id=880,
                    resource_type="discord_channel", resource_id=880, details={},
                ),
                AuditLogEntry(
                    guild_id=940, event_type="role_autorole_configured",
                    resource_type="discord_role", resource_id=880, details={},
                ),
                AuditLogEntry(
                    guild_id=941, event_type="channel_lock", channel_id=880,
                    resource_type="discord_channel", resource_id=880, details={},
                ),
            ])
            await session.commit()
        async with sessions() as session:
            channel_events = await AuditLogService(session).recent_for_resource(940, "discord_channel", 880)
            assert {row.event_type for row in channel_events} == {"channel_lock", "channel_unlock"}
            role_events = await AuditLogService(session).recent_for_resource(940, "discord_role", 880)
            assert [row.event_type for row in role_events] == ["role_autorole_configured"]
            assert await AuditLogService(session).recent_for_resource(940, "discord_channel", 999) == []
            with pytest.raises(ValueError):
                await AuditLogService(session).recent_for_resource(940, "discord_user", 880)
            with pytest.raises(ValueError):
                await AuditLogService(session).recent_for_resource(940, "discord_role", 0)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stale_audit_outbox_attempt_cannot_finalize_a_reclaimed_attempt():
    from datetime import datetime, timezone
    from sqlalchemy import select
    from calypsa.models import AuditNotificationAttempt, AuditNotificationOutbox

    engine, sessions, client, worker, row_id = await _durable_worker_fixture()
    try:
        first_claim = await worker._claim()
        assert first_claim is not None
        first_attempt = first_claim[3]
        second_attempt = first_attempt + 1
        now = datetime.now(timezone.utc)

        # Simulate lease recovery and a second worker claiming the same row.
        async with sessions() as session:
            async with session.begin():
                row = await session.get(AuditNotificationOutbox, row_id)
                previous_attempt = await session.scalar(
                    select(AuditNotificationAttempt).where(
                        AuditNotificationAttempt.outbox_id == row_id,
                        AuditNotificationAttempt.attempt_number == first_attempt,
                    )
                )
                previous_attempt.outcome = "interrupted"
                previous_attempt.failure_category = "stale_lease_recovered"
                previous_attempt.finished_at = now
                row.status = "processing"
                row.attempts = second_attempt
                row.claimed_at = now
                session.add(AuditNotificationAttempt(
                    outbox_id=row_id,
                    attempt_number=second_attempt,
                    outcome="processing",
                    started_at=now,
                ))

        accepted = await worker._finish(
            row_id, "delivered", attempt_number=first_attempt,
        )
        assert accepted is False

        async with sessions() as session:
            row = await session.get(AuditNotificationOutbox, row_id)
            attempts = list((await session.scalars(
                select(AuditNotificationAttempt).where(
                    AuditNotificationAttempt.outbox_id == row_id,
                ).order_by(AuditNotificationAttempt.attempt_number)
            )).all())
            assert row.status == "processing"
            assert row.attempts == second_attempt
            assert attempts[0].outcome == "interrupted"
            assert attempts[0].finished_at is not None
            assert attempts[1].outcome == "processing"
            assert attempts[1].finished_at is None

        assert await worker._finish(
            row_id, "delivered", attempt_number=second_attempt,
        ) is True
        async with sessions() as session:
            row = await session.get(AuditNotificationOutbox, row_id)
            assert row.status == "delivered"
    finally:
        await client.close()
        await engine.dispose()



@pytest.mark.asyncio
async def test_durable_worker_reclaims_expired_lease_with_autoflush_disabled():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from calypsa.models import AuditNotificationAttempt, AuditNotificationOutbox

    engine, sessions, client, worker, row_id = await _durable_worker_fixture()
    try:
        first_claim = await worker._claim()
        assert first_claim is not None
        first_attempt = first_claim[3]

        # The shared Database session factory has autoflush=False. Reclaim must
        # explicitly flush the stale-row transition before selecting pending rows.
        async with sessions() as session:
            async with session.begin():
                row = await session.get(AuditNotificationOutbox, row_id)
                row.claimed_at = datetime.now(timezone.utc) - timedelta(
                    seconds=worker.lease_seconds + 30
                )

        second_claim = await worker._claim()
        assert second_claim is not None
        assert second_claim[3] == first_attempt + 1

        async with sessions() as session:
            row = await session.get(AuditNotificationOutbox, row_id)
            attempts = list((await session.scalars(
                select(AuditNotificationAttempt).where(
                    AuditNotificationAttempt.outbox_id == row_id,
                ).order_by(AuditNotificationAttempt.attempt_number)
            )).all())
            assert row.status == "processing"
            assert row.attempts == second_claim[3]
            assert attempts[0].outcome == "interrupted"
            assert attempts[0].failure_category == "stale_lease_recovered"
            assert attempts[0].finished_at is not None
            assert attempts[1].outcome == "processing"
            assert attempts[1].finished_at is None
    finally:
        await client.close()
        await engine.dispose()



def test_audit_outbox_ready_index_covers_claim_ordering():
    from calypsa.models import AuditNotificationOutbox

    index = next(
        item for item in AuditNotificationOutbox.__table__.indexes
        if item.name == "ix_audit_outbox_status_available"
    )
    assert list(index.columns.keys()) == ["status", "available_at", "id"]



def test_audit_outbox_stale_lease_index_covers_recovery_filter():
    from calypsa.models import AuditNotificationOutbox

    index = next(
        item for item in AuditNotificationOutbox.__table__.indexes
        if item.name == "ix_audit_outbox_status_claimed"
    )
    assert list(index.columns.keys()) == ["status", "claimed_at", "id"]



def test_audit_history_retention_index_covers_guild_created_order():
    from calypsa.models import AuditLogEntry

    index = next(
        item for item in AuditLogEntry.__table__.indexes
        if item.name == "ix_audit_log_entries_guild_created"
    )
    assert list(index.columns.keys()) == ["guild_id", "created_at", "id"]



def test_audit_outbox_retention_indexes_cover_status_timestamp_ordering():
    from calypsa.models import AuditNotificationOutbox

    indexes = {
        item.name: list(item.columns.keys())
        for item in AuditNotificationOutbox.__table__.indexes
    }
    assert indexes["ix_audit_outbox_status_delivered"] == ["status", "delivered_at", "id"]
    assert indexes["ix_audit_outbox_status_created"] == ["status", "created_at", "id"]



def test_audit_outbox_entry_status_index_covers_active_delivery_guard():
    from calypsa.models import AuditNotificationOutbox

    index = next(
        item for item in AuditNotificationOutbox.__table__.indexes
        if item.name == "ix_audit_outbox_entry_status"
    )
    assert list(index.columns.keys()) == ["audit_log_entry_id", "status"]



def test_audit_outbox_guild_status_index_covers_statistics_and_pending_age():
    from calypsa.models import AuditNotificationOutbox

    index = next(
        item for item in AuditNotificationOutbox.__table__.indexes
        if item.name == "ix_audit_outbox_guild_status_created"
    )
    assert list(index.columns.keys()) == ["guild_id", "status", "created_at", "id"]



def test_audit_outbox_guild_status_claimed_index_covers_processing_age():
    from calypsa.models import AuditNotificationOutbox

    index = next(
        item for item in AuditNotificationOutbox.__table__.indexes
        if item.name == "ix_audit_outbox_guild_status_claimed"
    )
    assert list(index.columns.keys()) == ["guild_id", "status", "claimed_at"]



def test_audit_outbox_guild_failure_index_covers_failure_category_breakdown():
    from calypsa.models import AuditNotificationOutbox

    index = next(
        item for item in AuditNotificationOutbox.__table__.indexes
        if item.name == "ix_audit_outbox_guild_status_failure"
    )
    assert list(index.columns.keys()) == ["guild_id", "status", "last_failure_category"]



def test_audit_attempt_completion_fence_index_covers_exact_attempt_lookup():
    from calypsa.models import AuditNotificationAttempt

    index = next(
        item for item in AuditNotificationAttempt.__table__.indexes
        if item.name == "ix_audit_attempt_outbox_number_finished"
    )
    assert list(index.columns.keys()) == ["outbox_id", "attempt_number", "finished_at"]



def test_audit_attempt_recovery_index_covers_latest_unfinished_attempt():
    from calypsa.models import AuditNotificationAttempt

    index = next(
        item for item in AuditNotificationAttempt.__table__.indexes
        if item.name == "ix_audit_attempt_outbox_finished_id"
    )
    assert list(index.columns.keys()) == ["outbox_id", "finished_at", "id"]



def test_audit_attempt_outbox_outcome_index_covers_guild_attempt_statistics():
    from calypsa.models import AuditNotificationAttempt

    index = next(
        item for item in AuditNotificationAttempt.__table__.indexes
        if item.name == "ix_audit_attempt_outbox_outcome"
    )
    assert list(index.columns.keys()) == ["outbox_id", "outcome"]



def test_audit_attempt_outbox_id_index_covers_recent_diagnostic_history():
    from calypsa.models import AuditNotificationAttempt

    index = next(
        item for item in AuditNotificationAttempt.__table__.indexes
        if item.name == "ix_audit_attempt_outbox_id"
    )
    assert list(index.columns.keys()) == ["outbox_id", "id"]



def test_audit_resource_history_index_covers_stable_guild_resource_ordering():
    from calypsa.models import AuditLogEntry

    index = next(
        item for item in AuditLogEntry.__table__.indexes
        if item.name == "ix_audit_log_entries_guild_resource_created"
    )
    assert list(index.columns.keys()) == [
        "guild_id", "resource_type", "resource_id", "created_at", "id"
    ]



def test_audit_case_history_index_covers_case_filter_and_stable_ordering():
    from calypsa.models import AuditLogEntry

    index = next(
        item for item in AuditLogEntry.__table__.indexes
        if item.name == "ix_audit_log_entries_case_created"
    )
    assert list(index.columns.keys()) == ["moderation_case_id", "created_at", "id"]



@pytest.mark.asyncio
async def test_case_and_resource_audit_history_use_stable_id_tiebreaker_and_limits():
    from datetime import datetime, timezone
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import AuditLogEntry, Base, ModerationCase

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    timestamp = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                case = ModerationCase(
                    guild_id=950, case_number=3, target_user_id=3000,
                    moderator_user_id=2000, action="timeout", reason="Audit ordering",
                    status="completed",
                )
                session.add(case)
                await session.flush()
                for target_id in (10, 20, 30):
                    session.add(AuditLogEntry(
                        guild_id=950, event_type="moderation_action",
                        target_id=target_id, moderation_case_id=case.id,
                        created_at=timestamp, details={},
                    ))
                for event_type in ("channel_lock", "channel_unlock", "channel_update"):
                    session.add(AuditLogEntry(
                        guild_id=950, event_type=event_type,
                        resource_type="discord_channel", resource_id=880,
                        created_at=timestamp, details={},
                    ))
        async with sessions() as session:
            service = AuditLogService(session)
            case_rows = await service.recent_for_case(950, 3, limit=2)
            resource_rows = await service.recent_for_resource(
                950, "discord_channel", 880, limit=2,
            )
            assert [row.target_id for row in case_rows] == [30, 20]
            assert [row.event_type for row in resource_rows] == [
                "channel_update", "channel_unlock",
            ]
    finally:
        await engine.dispose()



def test_audit_case_history_composite_index_replaces_redundant_single_column_index():
    from calypsa.models import AuditLogEntry

    indexes = {
        item.name: list(item.columns.keys())
        for item in AuditLogEntry.__table__.indexes
    }
    assert indexes["ix_audit_log_entries_case_created"] == [
        "moderation_case_id", "created_at", "id"
    ]
    assert "ix_audit_log_entries_moderation_case_id" not in indexes



def test_audit_composite_indexes_replace_redundant_single_column_indexes():
    from calypsa.models import AuditLogEntry, AuditNotificationOutbox

    audit_indexes = {
        item.name: list(item.columns.keys())
        for item in AuditLogEntry.__table__.indexes
    }
    outbox_indexes = {
        item.name: list(item.columns.keys())
        for item in AuditNotificationOutbox.__table__.indexes
    }
    assert audit_indexes["ix_audit_log_entries_guild_created"] == [
        "guild_id", "created_at", "id"
    ]
    assert audit_indexes["ix_audit_log_entries_guild_resource_created"] == [
        "guild_id", "resource_type", "resource_id", "created_at", "id"
    ]
    assert "ix_audit_log_entries_guild_id" not in audit_indexes
    assert outbox_indexes["ix_audit_outbox_entry_status"] == [
        "audit_log_entry_id", "status"
    ]
    assert "ix_audit_notification_outbox_audit_log_entry_id" not in outbox_indexes



def test_audit_guild_created_composite_index_replaces_standalone_created_at_index():
    from calypsa.models import AuditLogEntry

    indexes = {
        item.name: list(item.columns.keys())
        for item in AuditLogEntry.__table__.indexes
    }
    assert indexes["ix_audit_log_entries_guild_created"] == [
        "guild_id", "created_at", "id"
    ]
    assert "ix_audit_log_entries_created_at" not in indexes



def test_audit_guild_id_order_index_covers_dashboard_latest_first_cursor_query():
    from calypsa.models import AuditLogEntry

    index = next(
        item for item in AuditLogEntry.__table__.indexes
        if item.name == "ix_audit_log_entries_guild_id_order"
    )
    assert list(index.columns.keys()) == ["guild_id", "id"]



def test_audit_guild_event_type_index_covers_filtered_dashboard_cursor_query():
    from calypsa.models import AuditLogEntry

    indexes = {
        item.name: list(item.columns.keys())
        for item in AuditLogEntry.__table__.indexes
    }
    assert indexes["ix_audit_log_entries_guild_event_type_id"] == [
        "guild_id", "event_type", "id"
    ]
    assert "ix_audit_log_entries_event_type" not in indexes



def test_audit_actor_and_target_filter_indexes_cover_dashboard_keyset_queries():
    from calypsa.models import AuditLogEntry

    indexes = {
        item.name: list(item.columns.keys())
        for item in AuditLogEntry.__table__.indexes
    }
    assert indexes["ix_audit_log_entries_guild_actor_id"] == [
        "guild_id", "actor_id", "id"
    ]
    assert indexes["ix_audit_log_entries_guild_target_id"] == [
        "guild_id", "target_id", "id"
    ]


@pytest.mark.asyncio
async def test_security_incident_retention_prunes_expired_rows_in_bounded_batches():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditOutboxRetentionWorker
    from calypsa.models import Base, SecurityIncident

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            async with session.begin():
                session.add_all([
                    SecurityIncident(
                        guild_id=940, event_type="expired_one", details={},
                        created_at=now - timedelta(days=400),
                    ),
                    SecurityIncident(
                        guild_id=941, event_type="expired_two", details={},
                        created_at=now - timedelta(days=500),
                    ),
                    SecurityIncident(
                        guild_id=942, event_type="recent", details={},
                        created_at=now - timedelta(days=100),
                    ),
                ])
        worker = AuditOutboxRetentionWorker(
            sessions, security_incident_retention_days=365, batch_size=1,
        )
        assert await worker.cleanup_once() == (0, 0)
        assert worker.last_deleted_security_incidents == 1
        assert worker.total_deleted_security_incidents == 1
        async with sessions() as session:
            remaining = list((await session.scalars(
                select(SecurityIncident).order_by(SecurityIncident.event_type)
            )).all())
            assert [row.event_type for row in remaining] == ["expired_one", "recent"]

        assert await worker.cleanup_once() == (0, 0)
        assert worker.last_deleted_security_incidents == 1
        assert worker.total_deleted_security_incidents == 2
        async with sessions() as session:
            remaining = list((await session.scalars(select(SecurityIncident))).all())
            assert [row.event_type for row in remaining] == ["recent"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_security_incident_retention_preserves_rows_inside_retention_period():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditOutboxRetentionWorker
    from calypsa.models import Base, SecurityIncident

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(SecurityIncident(
                guild_id=943, event_type="recent", details={},
                created_at=datetime.now(timezone.utc) - timedelta(days=30),
            ))
            await session.commit()
        worker = AuditOutboxRetentionWorker(sessions, security_incident_retention_days=365)
        assert await worker.cleanup_once() == (0, 0)
        assert worker.last_deleted_security_incidents == 0
        async with sessions() as session:
            assert len(list((await session.scalars(select(SecurityIncident))).all())) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_successful_retention_pass_clears_previous_error():
    from unittest.mock import AsyncMock
    from calypsa.audit_logging import AuditOutboxRetentionWorker

    worker = AuditOutboxRetentionWorker(lambda: None)
    worker.last_error_at = "2026-12-22T11:30:00+00:00"
    worker._prune_status = AsyncMock(return_value=0)
    worker._prune_history = AsyncMock(return_value=0)
    worker._prune_security_incidents = AsyncMock(return_value=0)

    await worker.cleanup_once()

    assert worker.last_error_at is None
    assert worker.last_run_at is not None
    worker._prune_status.assert_awaited()
    worker._prune_history.assert_awaited_once()
    worker._prune_security_incidents.assert_awaited_once()



@pytest.mark.asyncio
async def test_audit_outbox_retention_deletes_at_most_one_batch_per_status_per_pass():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select, func
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditOutboxRetentionWorker
    from calypsa.models import Base, AuditLogEntry, AuditNotificationOutbox

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        cutoff = datetime.now(timezone.utc) - timedelta(days=40)
        async with sessions() as session:
            async with session.begin():
                for index in range(3):
                    entry = AuditLogEntry(
                        guild_id=960, event_type=f"expired_{index}", details={},
                    )
                    session.add(entry)
                    await session.flush()
                    session.add(AuditNotificationOutbox(
                        audit_log_entry_id=entry.id, guild_id=960, channel_id=123,
                        payload={}, status="delivered",
                        delivered_at=cutoff - timedelta(days=index),
                        created_at=cutoff - timedelta(days=index),
                    ))
        worker = AuditOutboxRetentionWorker(
            sessions, delivered_retention_days=30, batch_size=1,
        )

        assert await worker.cleanup_once() == (1, 0)
        async with sessions() as session:
            remaining = await session.scalar(
                select(func.count()).select_from(AuditNotificationOutbox)
                .where(AuditNotificationOutbox.status == "delivered")
            )
            assert remaining == 2

        assert await worker.cleanup_once() == (1, 0)
        async with sessions() as session:
            remaining = await session.scalar(
                select(func.count()).select_from(AuditNotificationOutbox)
                .where(AuditNotificationOutbox.status == "delivered")
            )
            assert remaining == 1
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_durable_worker_pending_count_excludes_the_row_it_just_claimed():
    from sqlalchemy import select
    from calypsa.models import AuditLogEntry, AuditNotificationOutbox

    engine, sessions, client, worker, first_row_id = await _durable_worker_fixture()
    try:
        async with sessions() as session:
            async with session.begin():
                entry = AuditLogEntry(
                    guild_id=1, event_type="pending_metric_test", details={},
                )
                session.add(entry)
                await session.flush()
                second = AuditNotificationOutbox(
                    audit_log_entry_id=entry.id,
                    guild_id=1,
                    channel_id=123,
                    payload=discord.Embed(title="Still pending").to_dict(),
                )
                session.add(second)
                await session.flush()
                second_row_id = second.id

        claim = await worker._claim()
        assert claim is not None
        assert claim[0] == first_row_id
        assert worker.pending == 1

        async with sessions() as session:
            claimed = await session.get(AuditNotificationOutbox, first_row_id)
            remaining = await session.get(AuditNotificationOutbox, second_row_id)
            assert claimed is not None and claimed.status == "processing"
            assert remaining is not None and remaining.status == "pending"
            pending_rows = list((await session.scalars(
                select(AuditNotificationOutbox).where(
                    AuditNotificationOutbox.status == "pending",
                )
            )).all())
            assert [item.id for item in pending_rows] == [second_row_id]
    finally:
        await client.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit_emit_can_join_an_existing_panel_lock_transaction():
    from types import SimpleNamespace
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.audit_logging import AuditLogService
    from calypsa.models import AuditLogEntry, Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            async with session.begin():
                await AuditLogService(session).emit(
                    SimpleNamespace(id=975),
                    "reaction_role_panel_selection",
                    actor_id=123,
                    target_id=123,
                    details={"message_id": 456},
                    commit=False,
                )
                assert session.in_transaction()

        async with sessions() as observer:
            entry = await observer.scalar(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 975,
                    AuditLogEntry.event_type == "reaction_role_panel_selection",
                )
            )
            assert entry is not None
            assert entry.actor_id == 123
            assert entry.details == {"message_id": 456}
    finally:
        await engine.dispose()
