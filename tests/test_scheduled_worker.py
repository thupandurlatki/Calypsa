from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.channel_management import ChannelManagementError
from calypsa.community_workflows import CommunityWorkflowService
from calypsa.massban_approvals import MassbanApprovalError, MassbanExecutionOutcomeUnknown
from calypsa.models import AuditLogEntry, Base, ScheduledJob
from calypsa.moderation import ModerationOutcomeUnknown, ModerationPartialOutcome
from calypsa.scheduler import EXTERNAL_EFFECT_JOB_TYPES, SchedulerError, SchedulerService
from calypsa.scheduled_worker import ScheduledJobWorker


class _TestDatabase:
    def __init__(self, sessions):
        self.sessions = sessions

    @asynccontextmanager
    async def session(self):
        async with self.sessions() as session:
            yield session


class FakeTicketChannel:
    def __init__(self, guild, channel_id, *, delete_before_failure=False):
        self.guild = guild
        self.id = channel_id
        self.delete_calls = 0
        self.fail_first_delete = True
        self.delete_before_failure = delete_before_failure

    async def history(self, *, limit, oldest_first=False):
        if False:
            yield None

    async def delete(self, *, delay=10):
        self.delete_calls += 1
        if self.fail_first_delete:
            self.fail_first_delete = False
            if self.delete_before_failure:
                self.guild.channels.pop(self.id, None)
            raise RuntimeError("Discord channel deletion response was lost.")
        self.guild.channels.pop(self.id, None)



class FakeChannel:
    def __init__(self, guild):
        self.guild = guild
        self.sent = []
        self.next_message_id = 7001
        self.error = None

    async def send(self, content, *, allowed_mentions):
        if self.error is not None:
            raise self.error
        self.sent.append((content, allowed_mentions))
        message = SimpleNamespace(id=self.next_message_id)
        self.next_message_id += 1
        return message


@pytest.mark.asyncio
async def test_worker_dispatches_allowlisted_message_and_rejects_unknown_type():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)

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
            assert stored_message.delivered_message_id == 7001
            assert stored_message.delivered_at is not None
            delivery_event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "scheduled_job_delivered",
                AuditLogEntry.details["job_id"].as_integer() == message_job.id,
            ))
            assert delivery_event is not None
            assert delivery_event.details["message_id"] == 7001
            assert stored_unknown.status == "queued"
            assert stored_unknown.attempts == 1
            assert stored_unknown.last_error == "No handler is registered for this job type."
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_massban_handler_preserves_ambiguous_approval_errors(monkeypatch):
    reviewer = SimpleNamespace(id=902)
    guild = SimpleNamespace(id=900, get_member=lambda member_id: reviewer if member_id == 902 else None)
    worker = ScheduledJobWorker(
        SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == 900 else None),
        database=object(),
    )

    async def fail_after_possible_side_effect(*_args, **_kwargs):
        raise MassbanExecutionOutcomeUnknown("Could not persist a target result after execution started.")

    monkeypatch.setattr(
        "calypsa.scheduled_worker.execute_approved_massban",
        fail_after_possible_side_effect,
    )
    with pytest.raises(MassbanExecutionOutcomeUnknown, match="Could not persist"):
        await worker._execute_approved_massban(
            900, {"request_id": 123, "reviewer_id": reviewer.id}, 456,
        )


@pytest.mark.asyncio
async def test_massban_handler_maps_preflight_approval_errors_to_terminal_scheduler_errors(monkeypatch):
    reviewer = SimpleNamespace(id=902)
    guild = SimpleNamespace(id=900, get_member=lambda member_id: reviewer if member_id == 902 else None)
    worker = ScheduledJobWorker(
        SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == 900 else None),
        database=object(),
    )

    async def reject_preflight(*_args, **_kwargs):
        raise MassbanApprovalError("Reviewer is no longer authorized to execute this request.")

    monkeypatch.setattr(
        "calypsa.scheduled_worker.execute_approved_massban",
        reject_preflight,
    )
    with pytest.raises(SchedulerError, match="no longer authorized"):
        await worker._execute_approved_massban(
            900, {"request_id": 123, "reviewer_id": reviewer.id}, 456,
        )


def test_worker_handler_registry_matches_external_effect_safety_registry():
    worker = ScheduledJobWorker(
        SimpleNamespace(get_guild=lambda _guild_id: None),
        database=None,
    )

    # Every registered worker handler can trigger a Discord side effect and
    # therefore must cross the durable delivery-start boundary. Conversely,
    # every external-effect job type must have a trusted handler; otherwise
    # it can be claimed by the scheduler but never safely dispatched. Enforce
    # both directions explicitly so future additions update both registries.
    handler_types = set(worker.handlers)
    assert handler_types.issubset(EXTERNAL_EFFECT_JOB_TYPES)
    assert EXTERNAL_EFFECT_JOB_TYPES.issubset(handler_types)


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
            await worker._send_message(900, {"channel_id": 901, "content": "@everyone"}, 1)
        channel.guild = guild
        await worker._send_message(900, {"channel_id": 901, "content": "@everyone"}, 1)
        assert channel.sent[0][1].to_dict()["parse"] == []
        with pytest.raises(SchedulerError, match="1–2000"):
            await worker._send_message(900, {"channel_id": 901, "content": " "}, 1)
        assert len(channel.sent) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_expired_started_message_delivery_becomes_unknown_not_retried():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    try:
        async with sessions() as session:
            service = SchedulerService(session)
            job = await service.enqueue(
                guild_id=900, job_type="send_message",
                payload={"channel_id": 901, "content": "Potentially delivered"},
                run_at=now - timedelta(seconds=1),
            )
            await session.commit()
            async with session.begin():
                claimed = (await service.claim_due(now=now, lease_seconds=30))[0]
                assert await service.mark_delivery_started(
                    job_id=job.id, lease_token=claimed.lease_token, now=now,
                )
            async with session.begin():
                assert await service.claim_due(now=now + timedelta(seconds=31)) == []
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.lease_token is None
            assert "outcome is unknown" in stored.last_error
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "scheduled_job_delivery_unknown",
            ))).all())
            assert len(events) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ambiguous_discord_send_error_is_not_automatically_retried():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    guild = SimpleNamespace(id=900, get_channel=lambda channel_id: channel)
    channel = FakeChannel(guild)
    channel.error = TimeoutError("request timed out after send attempt")
    bot = SimpleNamespace(get_guild=lambda guild_id: guild)
    worker = ScheduledJobWorker(bot, database)
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type="send_message",
                payload={"channel_id": 901, "content": "Do not duplicate"},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
            )
            await session.commit()
        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_custom_non_message_handler_result_is_not_stored_as_discord_message_id():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    bot = SimpleNamespace(get_guild=lambda guild_id: None)
    worker = ScheduledJobWorker(bot, database)
    worker.register("custom_task", _return_custom_reference)
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type="custom_task", payload={},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
            )
            await session.commit()
        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "succeeded"
            assert stored.delivered_message_id is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_channel_action_fetches_actor_when_member_cache_misses(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    actor = SimpleNamespace(id=902)
    fetched = []

    async def fetch_member(user_id):
        fetched.append(user_id)
        return actor

    guild = SimpleNamespace(
        id=900, owner_id=actor.id, get_member=lambda _user_id: None,
        fetch_member=fetch_member,
        get_channel=lambda channel_id: channel if channel_id == 901 else None,
    )
    channel = SimpleNamespace(id=901, guild=guild)
    bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None)
    worker = ScheduledJobWorker(bot, database)
    mutations = []

    async def fake_lock(_service, target, member):
        mutations.append((target.id, member.id))

    monkeypatch.setattr("calypsa.scheduled_worker.ChannelManagementService.lock", fake_lock)
    try:
        result = await worker._execute_channel_action(
            900, {"actor_id": actor.id, "action": "lock", "channel_id": 901}, 77,
        )
        assert result == 901
        assert fetched == [actor.id]
        assert mutations == [(901, actor.id)]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ambiguous_dashboard_purge_is_marked_delivery_unknown_not_retried():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    bot = SimpleNamespace(get_guild=lambda _guild_id: None)
    worker = ScheduledJobWorker(bot, database)
    calls = []

    async def ambiguous_purge(_guild_id, _payload, _job_id):
        calls.append("purge")
        raise ChannelManagementError("Purge outcome is unknown; Discord may have deleted some messages.")

    worker.handlers["channel_action"] = ambiguous_purge
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type="channel_action",
                payload={"actor_id": 902, "action": "purge", "channel_id": 901, "amount": 10},
                run_at=datetime.now(UTC) - timedelta(seconds=1), max_attempts=1,
            )
            await session.commit()
        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
            assert "outcome is unknown" in stored.last_error.casefold()
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
        assert calls == ["purge"]
    finally:
        await engine.dispose()


async def _return_custom_reference(guild_id: int, payload: dict[str, object], job_id: int) -> int:
    return 777



@pytest.mark.parametrize(
    ("action", "error_message"),
    [
        ("lock", "Discord lock outcome is unknown; saved overwrite state was retained."),
        ("unlock", "Discord unlock outcome is unknown; saved state was retained."),
        ("slowmode", "Discord slowmode outcome is unknown; inspect the channel before retrying."),
        ("lockdown_full", "Full-server lockdown partially completed; inspect affected channels."),
        ("lockdown_slow", "Global slowmode partially completed; inspect affected channels."),
        ("lockdown_disable", "Disable lockdown partially completed; inspect affected channels."),
    ],
)
@pytest.mark.asyncio
async def test_ambiguous_channel_mutation_outcomes_are_not_retried(action, error_message):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)
    calls = []

    async def ambiguous_action(_guild_id, _payload, _job_id):
        calls.append(action)
        raise ChannelManagementError(error_message)

    worker.handlers["channel_action"] = ambiguous_action
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900,
                job_type="channel_action",
                payload={"actor_id": 902, "action": action, "channel_id": 901},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
                max_attempts=1,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
            assert "outcome is unknown" in stored.last_error.casefold() or "partially completed" in stored.last_error.casefold()
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
        assert calls == [action]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unexpected_channel_action_error_is_delivery_unknown():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)
    calls = []

    async def transport_failure(_guild_id, _payload, _job_id):
        calls.append("called")
        raise TimeoutError("connection dropped after Discord request")

    worker.handlers["channel_action"] = transport_failure
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900,
                job_type="channel_action",
                payload={"actor_id": 902, "action": "purge", "channel_id": 901, "amount": 10},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
                max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
            assert "connection dropped" in stored.last_error
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
        assert calls == ["called"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_definite_channel_action_rejection_remains_terminal_failure():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)

    async def rejected_action(_guild_id, _payload, _job_id):
        raise ChannelManagementError("Discord rejected the slowmode update.")

    worker.handlers["channel_action"] = rejected_action
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900,
                job_type="channel_action",
                payload={"actor_id": 902, "action": "slowmode", "channel_id": 901, "slowmode_seconds": 30},
                run_at=datetime.now(UTC) - timedelta(seconds=1),
                max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "failed"
            assert stored.attempts == 1
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
    finally:
        await engine.dispose()

@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (RuntimeError("database persistence failed after a partial massban"), "delivery_unknown"),
        (MassbanExecutionOutcomeUnknown("Could not persist a started target result."), "delivery_unknown"),
        (SchedulerError("Massban payload failed preflight validation."), "failed"),
    ],
)
@pytest.mark.asyncio
async def test_massban_worker_failure_is_quarantined_or_terminal(error, expected_status):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)
    calls = []

    async def fail_massban(_guild_id, _payload, _job_id):
        calls.append("massban")
        raise error

    worker.handlers["massban_execute"] = fail_massban
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type="massban_execute", payload={},
                run_at=datetime.now(UTC) - timedelta(seconds=1), max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == expected_status
            assert stored.attempts == 1
            if expected_status == "delivery_unknown":
                assert stored.delivery_started_at is not None
            else:
                assert stored.delivery_started_at is None
            if expected_status == "delivery_unknown":
                events = (await session.scalars(select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 900,
                    AuditLogEntry.event_type == "scheduled_job_delivery_unknown",
                ))).all()
                assert len(events) == 1
                assert events[0].details["job_id"] == job.id
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
        assert calls == ["massban"]
    finally:
        await engine.dispose()


@pytest.mark.parametrize("job_type", ["community_poll_create", "community_giveaway_create"])
@pytest.mark.asyncio
async def test_ambiguous_community_creation_is_not_automatically_retried(job_type):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)
    calls = []

    async def publish_then_fail(_guild_id, _payload, _job_id):
        calls.append("published")
        raise RuntimeError("database persistence failed after the Discord announcement")

    worker.handlers[job_type] = publish_then_fail
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type=job_type, payload={},
                run_at=datetime.now(UTC) - timedelta(seconds=1), max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
            assert stored.delivery_started_at is not None
            events = (await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 900,
                AuditLogEntry.event_type == "scheduled_job_delivery_unknown",
            ))).all()
            assert len(events) == 1
            assert events[0].details["job_id"] == job.id
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
        assert calls == ["published"]
    finally:
        await engine.dispose()


@pytest.mark.parametrize("job_type", ["community_poll_create", "community_giveaway_create"])
@pytest.mark.asyncio
async def test_community_creation_preflight_scheduler_error_is_terminal(job_type):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)

    async def reject_before_discord(_guild_id, _payload, _job_id):
        raise SchedulerError("Target channel is unavailable.")

    worker.handlers[job_type] = reject_before_discord
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type=job_type, payload={},
                run_at=datetime.now(UTC) - timedelta(seconds=1), max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "failed"
            assert stored.attempts == 1
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
    finally:
        await engine.dispose()

@pytest.mark.parametrize("delete_before_failure", [False, True])
@pytest.mark.asyncio
async def test_ticket_close_unknown_outcome_can_resume_or_reconcile(monkeypatch, delete_before_failure):
    monkeypatch.setattr(discord, "TextChannel", FakeTicketChannel)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    actor = SimpleNamespace(id=902, roles=[])
    channels = {}
    guild = SimpleNamespace(
        id=900, owner_id=900, channels=channels,
        get_member=lambda user_id: actor if user_id == actor.id else None,
        get_channel=lambda channel_id: channels.get(channel_id),
        get_role=lambda _role_id: None,
    )
    channel = FakeTicketChannel(guild, 901, delete_before_failure=delete_before_failure)
    channels[901] = channel
    bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None, user=None)
    worker = ScheduledJobWorker(bot, database)
    try:
        async with sessions() as session:
            await CommunityWorkflowService(session).create_ticket(900, 901, 902)
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type="ticket_close",
                payload={"actor_id": 902, "channel_id": 901},
                run_at=datetime.now(UTC) - timedelta(seconds=1), max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            ticket = await CommunityWorkflowService(session).ticket_for_close(901)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
            assert ticket is not None and ticket.status == "closed"

        action = "applied" if delete_before_failure else "not_applied"
        confirmation = "I_VERIFIED_ACTION_APPLIED" if delete_before_failure else "I_VERIFIED_ACTION_NOT_APPLIED"
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).resolve_delivery_unknown(
                    guild_id=900, job_id=job.id, actor_id=902,
                    action=action, confirmation=confirmation,
                )

        if not delete_before_failure:
            assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            ticket = await CommunityWorkflowService(session).ticket_for_close(901)
            assert stored.status == "succeeded"
            assert ticket is not None and ticket.status == "closed"
        assert 901 not in channels
        assert channel.delete_calls == (1 if delete_before_failure else 2)
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "outcome_type",
    [ModerationOutcomeUnknown, ModerationPartialOutcome],
)
@pytest.mark.asyncio
async def test_moderation_review_required_outcomes_are_quarantined_not_marked_failed(outcome_type):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    worker = ScheduledJobWorker(SimpleNamespace(get_guild=lambda _guild_id: None), database)
    calls = []

    async def ambiguous_moderation(_guild_id, _payload, _job_id):
        calls.append("moderation")
        raise outcome_type(
            "Discord may have applied or partially applied the moderation action; inspect the moderation case."
        )

    worker.handlers["moderation_action"] = ambiguous_moderation
    try:
        async with sessions() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=900, job_type="moderation_action", payload={},
                run_at=datetime.now(UTC) - timedelta(seconds=1), max_attempts=3,
            )
            await session.commit()

        assert await worker.run_once() == 1
        async with sessions() as session:
            stored = await session.get(ScheduledJob, job.id)
            assert stored.status == "delivery_unknown"
            assert stored.attempts == 1
            assert stored.delivery_started_at is not None
            events = (await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 900,
                AuditLogEntry.event_type == "scheduled_job_delivery_unknown",
            ))).all()
            assert len(events) == 1
            assert events[0].details["job_id"] == job.id
        async with sessions() as session:
            async with session.begin():
                assert await SchedulerService(session).claim_due() == []
        assert calls == ["moderation"]
    finally:
        await engine.dispose()


@pytest.mark.parametrize("message_channel_type", [discord.TextChannel, discord.ForumChannel])
@pytest.mark.asyncio
async def test_dashboard_global_slowmode_worker_includes_forum_and_media_channels(
    monkeypatch, message_channel_type,
):
    from unittest.mock import Mock
    from calypsa.channel_management import ChannelManagementService
    from calypsa.rbac import RBACService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)

    guild = SimpleNamespace(id=900, owner_id=902)
    actor = SimpleNamespace(id=902)
    guild.get_member = lambda member_id: actor if member_id == actor.id else None
    message_channel = Mock(spec=message_channel_type)
    message_channel.id = 901
    message_channel.name = "message-channel"
    message_channel.guild = guild
    voice_channel = Mock(spec=discord.VoiceChannel)
    voice_channel.id = 903
    voice_channel.guild = guild
    guild.channels = [message_channel, voice_channel]
    bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None)
    worker = ScheduledJobWorker(bot, database)
    applied = []

    async def allow_lockdown(_self, subject, permission):
        assert subject.guild_id == guild.id
        assert permission == "channels.lockdown"
        return SimpleNamespace(allowed=True)

    async def fake_lockdown_slowmode(_self, channel, member, seconds):
        applied.append((channel.id, member.id, seconds))

    monkeypatch.setattr(RBACService, "check", allow_lockdown)
    monkeypatch.setattr(ChannelManagementService, "lockdown_slowmode", fake_lockdown_slowmode)

    try:
        result = await worker._execute_channel_action(
            guild.id,
            {"actor_id": actor.id, "action": "lockdown_slow", "slowmode_seconds": 90},
            78,
        )
        assert result == guild.id
        assert applied == [(message_channel.id, actor.id, 90)]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_dashboard_temporary_role_expiry_is_persisted_before_discord_assignment():
    from calypsa.models import TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)

    class FakeRole:
        id = 903
        managed = False
        position = 2

        def is_default(self):
            return False

        def __ge__(self, other):
            return self.position >= other.position

    class FakeMember:
        def __init__(self, member_id, top_position=5):
            self.id = member_id
            self.bot = False
            self.roles = []
            self.top_role = SimpleNamespace(position=top_position)

        async def add_roles(self, role, *, reason):
            assert role.id == 903
            assert "Dashboard temporary role grant" in reason
            async with sessions() as session:
                stored = await session.scalar(select(TemporaryDiscordRole).where(
                    TemporaryDiscordRole.guild_id == 900,
                    TemporaryDiscordRole.user_id == 901,
                    TemporaryDiscordRole.role_id == role.id,
                ))
            assert stored is not None, "expiry tracking must be durable before Discord is mutated"
            self.expiry_seen_during_add = stored.expires_at

    role = FakeRole()
    actor = FakeMember(902, top_position=8)
    target = FakeMember(901)
    bot_member = SimpleNamespace(
        top_role=SimpleNamespace(position=10),
        guild_permissions=SimpleNamespace(manage_roles=True),
    )
    guild = SimpleNamespace(
        id=900,
        owner_id=902,
        me=bot_member,
        get_member=lambda member_id: {901: target, 902: actor}.get(member_id),
        get_role=lambda role_id: role if role_id == role.id else None,
    )
    bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None)
    worker = ScheduledJobWorker(bot, database)

    try:
        record_id = await worker._execute_role_action(
            guild.id,
            {"action": "temporary_grant", "actor_id": actor.id, "user_id": target.id,
             "role_id": role.id, "duration_seconds": 3600},
            79,
        )
        assert record_id > 0
        assert isinstance(target.expiry_seen_during_add, datetime)
        async with sessions() as session:
            stored = await session.get(TemporaryDiscordRole, record_id)
            assert stored is not None
            assert stored.expires_at == target.expiry_seen_during_add
    finally:
        await engine.dispose()



@pytest.mark.parametrize(("status", "record_retained"), [(403, False), (500, True)])
@pytest.mark.asyncio
async def test_dashboard_temporary_role_keeps_expiry_only_when_discord_outcome_is_ambiguous(
    status, record_retained,
):
    from calypsa.models import TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)

    class FakeRole:
        id = 913
        managed = False
        position = 2

        def is_default(self):
            return False

        def __ge__(self, other):
            return self.position >= other.position

    class FakeMember:
        def __init__(self, member_id, top_position=5, error=None):
            self.id = member_id
            self.bot = False
            self.roles = []
            self.top_role = SimpleNamespace(position=top_position)
            self.error = error

        async def add_roles(self, role, *, reason):
            assert role.id == 913
            async with sessions() as session:
                stored = await session.scalar(select(TemporaryDiscordRole).where(
                    TemporaryDiscordRole.guild_id == 910,
                    TemporaryDiscordRole.user_id == 911,
                    TemporaryDiscordRole.role_id == role.id,
                ))
            assert stored is not None
            if self.error is not None:
                raise self.error

    response = SimpleNamespace(status=status, reason="Forbidden" if status == 403 else "Server Error")
    error = (
        discord.Forbidden(response, "Discord rejected the role assignment.")
        if status == 403
        else discord.HTTPException(response, "Discord role assignment response was lost.")
    )
    role = FakeRole()
    actor = FakeMember(912, top_position=8)
    target = FakeMember(911, error=error)
    bot_member = SimpleNamespace(
        top_role=SimpleNamespace(position=10),
        guild_permissions=SimpleNamespace(manage_roles=True),
    )
    guild = SimpleNamespace(
        id=910,
        owner_id=912,
        me=bot_member,
        get_member=lambda member_id: {911: target, 912: actor}.get(member_id),
        get_role=lambda role_id: role if role_id == role.id else None,
    )
    worker = ScheduledJobWorker(
        SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None),
        database,
    )

    try:
        with pytest.raises((discord.Forbidden, discord.HTTPException)):
            await worker._execute_role_action(
                guild.id,
                {"action": "temporary_grant", "actor_id": actor.id, "user_id": target.id,
                 "role_id": role.id, "duration_seconds": 3600},
                80,
            )
        async with sessions() as session:
            stored = await session.scalar(select(TemporaryDiscordRole).where(
                TemporaryDiscordRole.guild_id == guild.id,
                TemporaryDiscordRole.user_id == target.id,
                TemporaryDiscordRole.role_id == role.id,
            ))
        assert (stored is not None) is record_retained
    finally:
        await engine.dispose()


@pytest.mark.parametrize("scenario", ["permission_revoked", "bot_target", "owner_target", "preexisting_role"])
@pytest.mark.asyncio
async def test_dashboard_temporary_role_worker_rechecks_permission_and_target_policy(
    monkeypatch, scenario,
):
    from calypsa.rbac import RBACService
    from calypsa.models import TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)

    class FakeRole:
        id = 923
        managed = False
        position = 2

        def is_default(self):
            return False

        def __ge__(self, other):
            return self.position >= other.position

    class FakeMember:
        def __init__(self, member_id, *, top_position=5, bot=False):
            self.id = member_id
            self.bot = bot
            self.roles = []
            self.top_role = SimpleNamespace(position=top_position)
            self.add_calls = 0

        async def add_roles(self, *_args, **_kwargs):
            self.add_calls += 1

    role = FakeRole()
    actor = FakeMember(922, top_position=8)
    target = FakeMember(921, bot=(scenario == "bot_target"))
    if scenario == "preexisting_role":
        target.roles.append(role)
    owner_id = target.id if scenario == "owner_target" else 999
    bot_member = SimpleNamespace(
        top_role=SimpleNamespace(position=10),
        guild_permissions=SimpleNamespace(manage_roles=True),
    )
    guild = SimpleNamespace(
        id=920,
        owner_id=owner_id,
        me=bot_member,
        get_member=lambda member_id: {921: target, 922: actor}.get(member_id),
        get_role=lambda role_id: role if role_id == role.id else None,
    )
    worker = ScheduledJobWorker(
        SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None),
        database,
    )

    async def fake_check(_self, subject, permission):
        assert subject.guild_id == guild.id
        assert subject.user_id == actor.id
        assert permission == "roles.manage"
        return SimpleNamespace(allowed=(scenario != "permission_revoked"))

    monkeypatch.setattr(RBACService, "check", fake_check)

    try:
        expected = (
            "roles.manage" if scenario == "permission_revoked"
            else "already has this role" if scenario == "preexisting_role"
            else "bots or the server owner"
        )
        with pytest.raises(SchedulerError, match=expected):
            await worker._execute_role_action(
                guild.id,
                {"action": "temporary_grant", "actor_id": actor.id, "user_id": target.id,
                 "role_id": role.id, "duration_seconds": 3600},
                81,
            )
        assert target.add_calls == 0
        async with sessions() as session:
            assert await session.scalar(select(TemporaryDiscordRole)) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_structure_restore_cancellation_records_unknown_outcome_and_keeps_snapshot_locked(monkeypatch):
    import asyncio
    from calypsa import scheduled_worker as worker_module
    from calypsa.models import GuildStructureSnapshot
    from calypsa.structure_recovery import StructureRecoveryService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database = _TestDatabase(sessions)
    guild = SimpleNamespace(id=910, get_member=lambda actor_id: actor if actor_id == 911 else None)
    actor = SimpleNamespace(id=911)
    bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == 910 else None)
    worker = ScheduledJobWorker(bot, database)

    async def cancel_during_discord_restore(*_args, **_kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(
        worker_module, "restore_structure_snapshot", cancel_during_discord_restore,
    )
    try:
        async with sessions() as session:
            snapshot = GuildStructureSnapshot(
                guild_id=910, structure_type="role", structure_id=912,
                payload={
                    "name": "Helpers", "permissions": 0, "colour": 0,
                    "hoist": False, "mentionable": False, "position": 1,
                },
                status="available",
            )
            session.add(snapshot)
            await session.commit()
            snapshot_id = snapshot.id
            token, _expires = await StructureRecoveryService(session).create_request(
                910, snapshot_id, 911,
            )

        with pytest.raises(asyncio.CancelledError):
            await worker._execute_structure_restore(
                910, {"actor_id": 911, "token": token, "reason": "test cancellation"}, 913,
            )

        async with sessions() as session:
            stored = await session.get(GuildStructureSnapshot, snapshot_id)
            assert stored is not None
            assert stored.status == "recovering"
            assert stored.recovery_started_at is not None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 910,
                AuditLogEntry.event_type == "structure_recovery_outcome_unknown",
            ))).all())
            assert len(events) == 1
            assert events[0].details["snapshot_id"] == snapshot_id
            assert events[0].details["outcome"] == "unknown"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_moderation_worker_fetches_operator_and_target_when_member_cache_misses(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.moderation import ModerationService
    from calypsa.scheduled_worker import ScheduledJobWorker

    actor = SimpleNamespace(id=42, source="fresh")
    target = SimpleNamespace(id=123456789012345678, source="fresh")
    stale_actor = SimpleNamespace(id=42, source="cached")
    stale_target = SimpleNamespace(id=target.id, source="cached")
    fetched = []

    class Guild:
        owner_id = 900

        def get_member(self, user_id):
            return {42: stale_actor, target.id: stale_target}[user_id]

        async def fetch_member(self, user_id):
            fetched.append(user_id)
            return {42: actor, target.id: target}[user_id]

    guild = Guild()

    class Bot:
        def get_guild(self, guild_id):
            assert guild_id == 100
            return guild

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    calls = []

    async def execute(self, received_guild, received_actor, received_target, action, reason, *, duration=None):
        calls.append((received_guild, received_actor, received_target, action, reason, duration))
        return SimpleNamespace(case_number=55)

    monkeypatch.setattr(ModerationService, "execute", execute)
    worker = ScheduledJobWorker(Bot(), Database())
    result = await worker._execute_moderation_action(100, {
        "actor_id": 42,
        "target_user_id": target.id,
        "action": "warn",
        "reason": "Dashboard warning",
        "duration_seconds": None,
    }, 99)

    assert result == 55
    assert fetched == [42, target.id]
    assert calls == [(guild, actor, target, "warn", "Dashboard warning", None)]


@pytest.mark.asyncio
async def test_dashboard_moderation_worker_fails_closed_when_target_left_server(monkeypatch):
    from types import SimpleNamespace

    from calypsa.scheduler import SchedulerError
    from calypsa.scheduled_worker import ScheduledJobWorker

    actor = SimpleNamespace(id=42)

    class Guild:
        owner_id = 900

        def get_member(self, user_id):
            return actor if user_id == 42 else None

        async def fetch_member(self, user_id):
            if user_id == 42:
                return actor
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "missing")

    class Bot:
        def get_guild(self, _guild_id):
            return Guild()

    worker = ScheduledJobWorker(Bot(), SimpleNamespace())
    with pytest.raises(SchedulerError, match="target member is no longer in this server"):
        await worker._execute_moderation_action(100, {
            "actor_id": 42,
            "target_user_id": 123456789012345678,
            "action": "warn",
            "reason": "Dashboard warning",
            "duration_seconds": None,
        }, 99)


@pytest.mark.asyncio
async def test_dashboard_discord_role_creation_worker_creates_no_permission_role_and_audits(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.rbac import RBACService
    from calypsa.scheduled_worker import ScheduledJobWorker

    actor = SimpleNamespace(id=42, guild_permissions=SimpleNamespace(manage_roles=True))
    bot_member = SimpleNamespace(
        id=999,
        guild_permissions=SimpleNamespace(manage_roles=True),
        top_role=SimpleNamespace(position=50),
    )
    created = SimpleNamespace(
        id=777, name="Community Helper", colour=discord.Colour(0x5865F2),
    )
    calls = []
    audit_rows = []

    class Guild:
        owner_id = 900
        roles = []

        async def fetch_member(self, user_id):
            return {42: actor, 999: bot_member}[user_id]

        async def fetch_roles(self):
            return list(self.roles)

        async def create_role(self, **kwargs):
            calls.append(kwargs)
            self.roles.append(created)
            return created

    guild = Guild()

    class Bot:
        user = SimpleNamespace(id=999)

        def get_guild(self, guild_id):
            assert guild_id == 100
            return guild

    class Session:
        def add(self, row):
            audit_rows.append(row)

        async def commit(self):
            return None

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def allowed(self, subject, permission):
        assert subject.guild_id == 100
        assert subject.user_id == 42
        assert permission == "roles.manage"
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr(RBACService, "check", allowed)
    worker = ScheduledJobWorker(Bot(), Database())
    result = await worker._execute_role_action(100, {
        "action": "create", "actor_id": 42, "name": "Community Helper", "color": 0x5865F2,
    }, 91)

    assert result == 777
    assert len(calls) == 1
    assert calls[0]["name"] == "Community Helper"
    assert calls[0]["permissions"].value == 0
    assert calls[0]["colour"].value == 0x5865F2
    assert calls[0]["hoist"] is False
    assert calls[0]["mentionable"] is False
    assert len(audit_rows) == 1
    assert audit_rows[0].event_type == "discord_role_created"
    assert audit_rows[0].actor_id == 42
    assert audit_rows[0].target_id == 777
    assert audit_rows[0].details["permissions"] == 0
    assert audit_rows[0].details["job_id"] == 91


@pytest.mark.asyncio
async def test_dashboard_discord_role_creation_worker_rejects_duplicate_names(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.rbac import RBACService
    from calypsa.scheduler import SchedulerError
    from calypsa.scheduled_worker import ScheduledJobWorker

    actor = SimpleNamespace(id=42, guild_permissions=SimpleNamespace(manage_roles=True))
    bot_member = SimpleNamespace(
        id=999, guild_permissions=SimpleNamespace(manage_roles=True),
        top_role=SimpleNamespace(position=50),
    )

    class Guild:
        owner_id = 900
        roles = []

        async def fetch_member(self, user_id):
            return {42: actor, 999: bot_member}[user_id]

        async def fetch_roles(self):
            return [SimpleNamespace(name="community helper")]

        async def create_role(self, **kwargs):
            raise AssertionError("duplicate Discord role must not be created")

    class Bot:
        user = SimpleNamespace(id=999)

        def get_guild(self, _guild_id):
            return Guild()

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def allowed(self, _subject, _permission):
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr(RBACService, "check", allowed)
    worker = ScheduledJobWorker(Bot(), Database())
    with pytest.raises(SchedulerError, match="already exists"):
        await worker._execute_role_action(100, {
            "action": "create", "actor_id": 42, "name": "Community Helper", "color": 0,
        }, 92)


@pytest.mark.asyncio
async def test_dashboard_discord_role_creation_worker_rechecks_discord_manage_roles(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.rbac import RBACService
    from calypsa.scheduler import SchedulerError
    from calypsa.scheduled_worker import ScheduledJobWorker

    actor = SimpleNamespace(id=42, guild_permissions=SimpleNamespace(manage_roles=False))
    bot_member = SimpleNamespace(
        id=999, guild_permissions=SimpleNamespace(manage_roles=True),
        top_role=SimpleNamespace(position=50),
    )

    class Guild:
        owner_id = 900
        roles = []

        async def fetch_member(self, user_id):
            return {42: actor, 999: bot_member}[user_id]

        async def fetch_roles(self):
            return []

        async def create_role(self, **kwargs):
            raise AssertionError("missing actor permission must block role creation")

    class Bot:
        user = SimpleNamespace(id=999)

        def get_guild(self, _guild_id):
            return Guild()

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def allowed(self, _subject, _permission):
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr(RBACService, "check", allowed)
    worker = ScheduledJobWorker(Bot(), Database())
    with pytest.raises(SchedulerError, match="operator needs Discord Manage Roles"):
        await worker._execute_role_action(100, {
            "action": "create", "actor_id": 42, "name": "Community Helper", "color": 0,
        }, 93)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "initial_roles", "expected_event"),
    [
        ("assign_member", [], "discord_member_role_assigned"),
        ("revoke_member", ["selected"], "discord_member_role_revoked"),
    ],
)
async def test_dashboard_member_role_worker_revalidates_and_audits_one_role_change(
    monkeypatch, action, initial_roles, expected_event,
):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.rbac import RBACService
    from calypsa.scheduled_worker import ScheduledJobWorker

    class FakeRole:
        def __init__(self, role_id, name, position, *, managed=False, default=False):
            self.id = role_id
            self.name = name
            self.position = position
            self.managed = managed
            self.default = default

        def is_default(self):
            return self.default

        def __ge__(self, other):
            return self.position >= other.position

    role = FakeRole(234, "Community Helper", 10)
    everyone = FakeRole(100, "@everyone", 0, default=True)
    actor = SimpleNamespace(
        id=42, guild_permissions=SimpleNamespace(manage_roles=True),
        top_role=FakeRole(240, "Moderator", 40),
    )
    bot_member = SimpleNamespace(
        id=999, guild_permissions=SimpleNamespace(manage_roles=True),
        top_role=FakeRole(250, "Calypsa", 50),
    )
    target = SimpleNamespace(id=123, roles=[role] if initial_roles else [])
    calls = []
    audits = []
    fetched_members = []

    async def add_roles(selected, *, reason):
        calls.append(("assign", selected.id, reason))
        target.roles.append(selected)

    async def remove_roles(selected, *, reason):
        calls.append(("revoke", selected.id, reason))
        target.roles.remove(selected)

    target.add_roles = add_roles
    target.remove_roles = remove_roles

    class Guild:
        owner_id = 900

        async def fetch_member(self, user_id):
            fetched_members.append(user_id)
            return {42: actor, 123: target, 999: bot_member}[user_id]

        async def fetch_roles(self):
            return [everyone, role]

    guild = Guild()

    class Bot:
        user = SimpleNamespace(id=999)

        def get_guild(self, guild_id):
            assert guild_id == 100
            return guild

    class Session:
        def add(self, row):
            audits.append(row)

        async def commit(self):
            return None

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def allowed(self, subject, permission):
        assert subject.guild_id == 100 and subject.user_id == 42
        assert permission == "roles.manage"
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr(RBACService, "check", allowed)
    worker = ScheduledJobWorker(Bot(), Database())
    result = await worker._execute_role_action(100, {
        "action": action,
        "actor_id": 42,
        "target_user_id": 123,
        "role_id": 234,
        "reason": "Staff-approved access change",
    }, 95)

    assert result == 123
    assert fetched_members == [42, 123, 999, 42, 123, 999]
    assert len(calls) == 1
    assert calls[0][0:2] == (
        "assign" if action == "assign_member" else "revoke", 234,
    )
    assert len(audits) == 1
    assert audits[0].event_type == expected_event
    assert audits[0].guild_id == 100
    assert audits[0].actor_id == 42
    assert audits[0].target_id == 123
    assert audits[0].resource_id == 234
    assert audits[0].details == {
        "job_id": 95,
        "role_name": "Community Helper",
        "action": "assign" if action == "assign_member" else "revoke",
    }


@pytest.mark.asyncio
async def test_dashboard_member_role_worker_rejects_hierarchy_and_managed_roles(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.rbac import RBACService
    from calypsa.scheduler import SchedulerError
    from calypsa.scheduled_worker import ScheduledJobWorker

    class FakeRole:
        def __init__(self, role_id, position, *, managed=False):
            self.id = role_id
            self.position = position
            self.managed = managed
            self.name = "Protected role"

        def is_default(self):
            return False

        def __ge__(self, other):
            return self.position >= other.position

    selected = FakeRole(234, 45)
    actor = SimpleNamespace(id=42, guild_permissions=SimpleNamespace(manage_roles=True), top_role=FakeRole(240, 40))
    bot_member = SimpleNamespace(id=999, guild_permissions=SimpleNamespace(manage_roles=True), top_role=FakeRole(250, 50))
    target = SimpleNamespace(id=123, roles=[])

    class Guild:
        owner_id = 900

        async def fetch_member(self, user_id):
            return {42: actor, 123: target, 999: bot_member}[user_id]

        async def fetch_roles(self):
            return [selected]

    class Bot:
        user = SimpleNamespace(id=999)

        def get_guild(self, _guild_id):
            return Guild()

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def allowed(self, _subject, _permission):
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr(RBACService, "check", allowed)
    worker = ScheduledJobWorker(Bot(), Database())
    with pytest.raises(SchedulerError, match="at or above your highest role"):
        await worker._execute_role_action(100, {
            "action": "assign_member", "actor_id": 42,
            "target_user_id": 123, "role_id": 234, "reason": "Test",
        }, 96)


@pytest.mark.asyncio
async def test_dashboard_member_role_worker_does_not_repeat_existing_assignment(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from calypsa.rbac import RBACService
    from calypsa.scheduled_worker import ScheduledJobWorker

    class FakeRole:
        id = 234
        name = "Community Helper"
        managed = False

        def is_default(self):
            return False

        def __ge__(self, other):
            return 10 >= other.position

    role = FakeRole()
    actor = SimpleNamespace(id=42, guild_permissions=SimpleNamespace(manage_roles=True), top_role=SimpleNamespace(position=40))
    bot_member = SimpleNamespace(id=999, guild_permissions=SimpleNamespace(manage_roles=True), top_role=SimpleNamespace(position=50))
    target = SimpleNamespace(id=123, roles=[role])

    async def unexpected(*_args, **_kwargs):
        raise AssertionError("an already-present role must not be added again")

    target.add_roles = unexpected
    target.remove_roles = unexpected

    class Guild:
        owner_id = 900

        async def fetch_member(self, user_id):
            return {42: actor, 123: target, 999: bot_member}[user_id]

        async def fetch_roles(self):
            return [role]

    class Bot:
        user = SimpleNamespace(id=999)

        def get_guild(self, _guild_id):
            return Guild()

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def allowed(self, _subject, _permission):
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr(RBACService, "check", allowed)
    worker = ScheduledJobWorker(Bot(), Database())
    result = await worker._execute_role_action(100, {
        "action": "assign_member", "actor_id": 42,
        "target_user_id": 123, "role_id": 234, "reason": "Idempotent request",
    }, 97)
    assert result == 123


@pytest.mark.asyncio
async def test_dashboard_member_role_worker_rejects_control_characters_before_discord_access():
    from types import SimpleNamespace

    from calypsa.scheduler import SchedulerError
    from calypsa.scheduled_worker import ScheduledJobWorker

    worker = ScheduledJobWorker(SimpleNamespace(), object())
    with pytest.raises(SchedulerError, match="payload is invalid"):
        await worker._execute_role_action(100, {
            "action": "assign_member",
            "actor_id": 42,
            "target_user_id": 123,
            "role_id": 234,
            "reason": "Bad\nreason",
        }, 98)


@pytest.mark.asyncio
async def test_dashboard_moderation_worker_rejects_control_characters_before_discord_access():
    from types import SimpleNamespace

    from calypsa.scheduler import SchedulerError
    from calypsa.scheduled_worker import ScheduledJobWorker

    worker = ScheduledJobWorker(SimpleNamespace(), object())
    with pytest.raises(SchedulerError, match="payload is invalid"):
        await worker._execute_moderation_action(100, {
            "actor_id": 42,
            "target_user_id": 123,
            "action": "warn",
            "reason": "Bad\\nreason",
            "duration_seconds": None,
        }, 99)
