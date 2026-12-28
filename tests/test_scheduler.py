from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, Base, ScheduledJob
from calypsa.scheduler import SchedulerError, SchedulerService, parse_schedule_time


@pytest_asyncio.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_enqueue_and_claim_only_due_jobs(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        due = await service.enqueue(
            guild_id=100, job_type="reminder", payload={"user_id": 42},
            run_at=now - timedelta(seconds=1),
        )
        future = await service.enqueue(
            guild_id=100, job_type="reminder", payload={"user_id": 43},
            run_at=now + timedelta(minutes=1),
        )
        await session.commit()
        async with session.begin():
            claimed = await service.claim_due(now=now)
            assert [item.id for item in claimed] == [due.id]
            assert claimed[0].status == "running"
            assert claimed[0].attempts == 1
            assert claimed[0].lease_token
            assert future.status == "queued"


@pytest.mark.asyncio
async def test_lease_expiry_allows_recovery_and_old_token_is_rejected(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now - timedelta(seconds=1),
        )
        await session.commit()
        async with session.begin():
            first = (await service.claim_due(now=now, lease_seconds=10))[0]
            old_token = first.lease_token
        async with session.begin():
            assert await service.complete(job_id=job.id, lease_token=old_token, now=now + timedelta(seconds=11)) is False
            recovered = (await service.claim_due(now=now + timedelta(seconds=11)))[0]
            assert recovered.attempts == 2
            assert recovered.lease_token != old_token
            assert await service.complete(job_id=job.id, lease_token=recovered.lease_token, now=now + timedelta(seconds=11)) is True
        await session.commit()
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "succeeded"
        assert stored.lease_token is None
        reclaimed = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "scheduled_job_lease_reclaimed",
            AuditLogEntry.details["job_id"].as_integer() == job.id,
        ))).all())
        assert len(reclaimed) == 1
        assert reclaimed[0].details["attempts"] == 2


@pytest.mark.asyncio
async def test_fail_uses_bounded_retry_and_eventually_stops(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={}, run_at=now,
            max_attempts=2,
        )
        await session.commit()
        async with session.begin():
            first = (await service.claim_due(now=now))[0]
            assert await service.fail(
                job_id=job.id, lease_token=first.lease_token,
                error="temporary failure", now=now,
            )
        async with session.begin():
            second = (await service.claim_due(now=now + timedelta(seconds=30)))[0]
            assert second.attempts == 2
            assert await service.fail(
                job_id=job.id, lease_token=second.lease_token,
                error="permanent failure", now=now + timedelta(seconds=30),
            )
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "failed"
        assert stored.last_error == "permanent failure"
        events = list((await session.scalars(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.details["job_id"].as_integer() == job.id,
            ).order_by(AuditLogEntry.id)
        )).all())
        assert [event.event_type for event in events] == [
            "scheduled_job_created",
            "scheduled_job_retry_scheduled",
            "scheduled_job_failed",
        ]
        assert events[1].details["attempts"] == 1
        assert events[1].details["max_attempts"] == 2
        assert events[1].details["retry_at"] == stored.run_at.isoformat()
        assert events[2].details["attempts"] == 2
        assert events[2].details["max_attempts"] == 2
        assert "permanent failure" not in str(events[2].details)




@pytest.mark.asyncio
async def test_failed_job_retry_requires_confirmation_is_guild_scoped_and_audited(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="send_message", payload={"channel_id": 55, "content": "Hello"},
            run_at=now, created_by=42, max_attempts=1,
        )
        await session.commit()
        async with session.begin():
            claimed = (await service.claim_due(now=now))[0]
            assert await service.fail(
                job_id=job.id, lease_token=claimed.lease_token,
                error="Definite client-side failure", now=now,
            )
        with pytest.raises(SchedulerError, match="I_CONFIRM_SAFE_RETRY"):
            await service.retry_failed(
                guild_id=100, job_id=job.id, actor_id=99, confirmation="yes", now=now,
            )
        async with session.begin():
            assert await service.retry_failed(
                guild_id=200, job_id=job.id, actor_id=99,
                confirmation="I_CONFIRM_SAFE_RETRY", now=now,
            ) is False
            assert await service.retry_failed(
                guild_id=100, job_id=job.id, actor_id=99,
                confirmation="I_CONFIRM_SAFE_RETRY", note="Reviewed failure", now=now,
            ) is True
            assert await service.retry_failed(
                guild_id=100, job_id=job.id, actor_id=99,
                confirmation="I_CONFIRM_SAFE_RETRY", now=now,
            ) is False
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "queued"
        assert stored.attempts == 0
        assert stored.run_at == now
        assert stored.last_error is None
        events = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "scheduled_job_manually_retried",
        ))).all())
        assert len(events) == 1
        assert events[0].actor_id == 99
        assert events[0].details["note"] == "Reviewed failure"


@pytest.mark.asyncio
async def test_failed_job_retry_rejects_non_failed_and_unknown_delivery_jobs(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        queued = await service.enqueue(
            guild_id=100, job_type="send_message", payload={}, run_at=now, max_attempts=1,
        )
        unknown = await service.enqueue(guild_id=100, job_type="send_message", payload={}, run_at=now)
        still_queued = await service.enqueue(
            guild_id=100, job_type="send_message", payload={}, run_at=now + timedelta(hours=1),
        )
        await session.commit()
        async with session.begin():
            claimed = await service.claim_due(now=now)
            for item in claimed:
                if item.id == unknown.id:
                    await service.mark_delivery_started(job_id=item.id, lease_token=item.lease_token, now=now)
                    await service.mark_delivery_unknown(
                        job_id=item.id, lease_token=item.lease_token, error="ambiguous", now=now,
                    )
                else:
                    await service.fail(job_id=item.id, lease_token=item.lease_token, error="failed", now=now)
            assert await service.retry_failed(
                guild_id=100, job_id=unknown.id, actor_id=9,
                confirmation="I_CONFIRM_SAFE_RETRY", now=now,
            ) is False
            assert await service.retry_failed(
                guild_id=100, job_id=still_queued.id, actor_id=9,
                confirmation="I_CONFIRM_SAFE_RETRY", now=now,
            ) is False
        assert queued.status == "failed"


@pytest.mark.asyncio
async def test_cancel_is_scoped_to_guild_creator_and_queued_state(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={}, run_at=now,
            created_by=42,
        )
        await session.commit()
        async with session.begin():
            assert not await service.cancel(guild_id=200, job_id=job.id, actor_id=42)
            assert not await service.cancel(guild_id=100, job_id=job.id, actor_id=99)
            assert await service.cancel(guild_id=100, job_id=job.id, actor_id=42)
            assert not await service.cancel(guild_id=100, job_id=job.id, actor_id=42)
        stored = await session.scalar(select(ScheduledJob).where(ScheduledJob.id == job.id))
        assert stored.status == "cancelled"


@pytest.mark.asyncio
async def test_cancel_cannot_revoke_a_job_after_worker_claim(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={}, run_at=now,
            created_by=42,
        )
        await session.commit()
        async with session.begin():
            claimed = await service.claim_due(now=now)
            assert [item.id for item in claimed] == [job.id]
            assert not await service.cancel(
                guild_id=100, job_id=job.id, actor_id=42,
            )
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "running"
        assert stored.lease_token == claimed[0].lease_token


@pytest.mark.asyncio
async def test_enqueue_rejects_invalid_payload_and_limits(sessions):
    async with sessions() as session:
        service = SchedulerService(session)
        with pytest.raises(SchedulerError):
            await service.enqueue(
                guild_id=100, job_type="bad type", payload={},
                run_at=datetime.now(UTC),
            )
        with pytest.raises(SchedulerError):
            await service.enqueue(
                guild_id=100, job_type="reminder", payload={"bad": object()},
                run_at=datetime.now(UTC),
            )
        with pytest.raises(SchedulerError):
            await service.enqueue(
                guild_id=100, job_type="reminder", payload={"text": "x" * (65 * 1024)},
                run_at=datetime.now(UTC),
            )



@pytest.mark.asyncio
async def test_failure_diagnostics_redact_common_credentials(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={}, run_at=now,
        )
        await session.commit()
        async with session.begin():
            claimed = (await service.claim_due(now=now))[0]
            await service.fail(
                job_id=job.id,
                lease_token=claimed.lease_token,
                error=(
                    "request failed: token=super-secret "
                    "github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 "
                    "postgresql+asyncpg://worker:p%40ss%3Aword@db.internal:5432/calypsa "
                    "redis://cache-user:cache%2Fsecret@redis.internal:6379/0"
                ),
                now=now,
            )
        stored = await session.get(ScheduledJob, job.id)
        assert "super-secret" not in stored.last_error
        assert "github_pat_" not in stored.last_error
        assert "p%40ss%3Aword" not in stored.last_error
        assert "cache%2Fsecret" not in stored.last_error
        assert "[REDACTED]@" in stored.last_error
        assert "db.internal:5432/calypsa" in stored.last_error
        assert "redis.internal:6379/0" in stored.last_error



@pytest.mark.asyncio
async def test_expired_lease_at_attempt_limit_becomes_terminal_failure(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now, max_attempts=1,
        )
        await session.commit()
        async with session.begin():
            claimed = (await service.claim_due(now=now, lease_seconds=10))[0]
            assert claimed.attempts == 1
        async with session.begin():
            assert await service.claim_due(now=now + timedelta(seconds=11)) == []
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "failed"
        assert stored.lease_token is None
        assert stored.lease_expires_at is None
        assert "maximum attempts" in stored.last_error
        failures = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "scheduled_job_failed",
            AuditLogEntry.details["job_id"].as_integer() == job.id,
        ))).all())
        assert len(failures) == 1
        assert failures[0].details["reason"] == "worker_lease_expired"
        assert failures[0].details["attempts"] == 1



def test_parse_schedule_time_requires_timezone_and_safe_future_window():
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    parsed = parse_schedule_time("2026-12-20T20:30:00+07:00", now=now)
    assert parsed == datetime(2026, 12, 20, 13, 30, tzinfo=UTC)

    with pytest.raises(SchedulerError, match="timezone"):
        parse_schedule_time("2026-12-20T20:30:00", now=now)
    with pytest.raises(SchedulerError, match="30 seconds"):
        parse_schedule_time("2026-12-20T12:00:10+00:00", now=now)
    with pytest.raises(SchedulerError, match="365 days"):
        parse_schedule_time("2027-12-21T12:00:00+00:00", now=now)
    with pytest.raises(SchedulerError, match="ISO-8601"):
        parse_schedule_time("tomorrow evening", now=now)


@pytest.mark.asyncio
async def test_job_listing_is_guild_scoped_and_creator_filter_is_enforced(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        first = await service.enqueue(
            guild_id=100, job_type="send_message", payload={}, run_at=now,
            created_by=10,
        )
        await service.enqueue(
            guild_id=100, job_type="send_message", payload={}, run_at=now,
            created_by=20,
        )
        await service.enqueue(
            guild_id=200, job_type="send_message", payload={}, run_at=now,
            created_by=10,
        )
        await session.commit()
        own = await service.list_jobs(guild_id=100, created_by=10)
        all_guild = await service.list_jobs(guild_id=100)
        assert [job.id for job in own] == [first.id]
        assert len(all_guild) == 2


@pytest.mark.asyncio
async def test_manager_can_cancel_another_creator_job_only_in_same_guild(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="send_message", payload={}, run_at=now,
            created_by=10,
        )
        await session.commit()
        async with session.begin():
            assert not await service.cancel(
                guild_id=200, job_id=job.id, actor_id=99, allow_manage=True,
            )
            assert await service.cancel(
                guild_id=100, job_id=job.id, actor_id=99, allow_manage=True,
            )
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "cancelled"


@pytest.mark.asyncio
async def test_schedule_approval_requires_different_actor_and_is_single_use(sessions):
    from calypsa.models import AuditLogEntry

    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="send_message",
            payload={"channel_id": 55, "content": "Hello"},
            run_at=datetime.now(UTC) + timedelta(hours=1),
            created_by=42, requires_approval=True,
        )
        await session.commit()
        assert job.status == "pending_approval"
        async with session.begin():
            assert await service.review_request(
                guild_id=100, job_id=job.id, actor_id=42, approve=True,
            ) is False
            assert await service.review_request(
                guild_id=200, job_id=job.id, actor_id=99, approve=True,
            ) is False
            assert await service.review_request(
                guild_id=100, job_id=job.id, actor_id=99, approve=True,
                note="Reviewed",
            ) is True
            assert await service.review_request(
                guild_id=100, job_id=job.id, actor_id=100, approve=False,
            ) is False
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "queued"
        assert stored.reviewed_by == 99
        assert stored.review_note == "Reviewed"
        events = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "scheduled_job_approved",
        ))).all())
        assert len(events) == 1


@pytest.mark.asyncio
async def test_schedule_rejection_is_terminal_and_never_claimed(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="send_message", payload={},
            run_at=now - timedelta(seconds=1), created_by=42,
            requires_approval=True,
        )
        await session.commit()
        async with session.begin():
            assert await service.review_request(
                guild_id=100, job_id=job.id, actor_id=99, approve=False,
                note="Not approved",
            )
        async with session.begin():
            assert await service.claim_due(now=now) == []
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "rejected"
        assert stored.reviewed_by == 99


@pytest.mark.asyncio
async def test_requester_can_cancel_pending_approval_but_not_other_request(sessions):
    async with sessions() as session:
        service = SchedulerService(session)
        own = await service.enqueue(
            guild_id=100, job_type="send_message", payload={},
            run_at=datetime.now(UTC) + timedelta(hours=1), created_by=42,
            requires_approval=True,
        )
        other = await service.enqueue(
            guild_id=100, job_type="send_message", payload={},
            run_at=datetime.now(UTC) + timedelta(hours=1), created_by=43,
            requires_approval=True,
        )
        await session.commit()
        async with session.begin():
            assert not await service.cancel(guild_id=100, job_id=other.id, actor_id=42)
            assert await service.cancel(guild_id=100, job_id=own.id, actor_id=42)
        assert (await session.get(ScheduledJob, own.id)).status == "cancelled"
        assert (await session.get(ScheduledJob, other.id)).status == "pending_approval"



@pytest.mark.asyncio
async def test_delivery_unknown_can_be_marked_sent_once_and_is_audited(sessions):
    async with sessions() as session:
        job = await SchedulerService(session).enqueue(
            guild_id=100, job_type="send_message",
            payload={"channel_id": 555, "content": "Announcement"},
            run_at=datetime.now(UTC), created_by=42,
        )
        job.status = "delivery_unknown"
        job.delivery_started_at = datetime.now(UTC)
        await session.commit()

        service = SchedulerService(session)
        with pytest.raises(SchedulerError, match="I_VERIFIED_DELIVERY"):
            await service.resolve_delivery_unknown(
                guild_id=100, job_id=job.id, actor_id=99,
                action="sent", confirmation="yes",
            )
        assert await service.resolve_delivery_unknown(
            guild_id=100, job_id=job.id, actor_id=99,
            action="sent", confirmation="I_VERIFIED_DELIVERY",
            note="Confirmed in destination channel.",
        )
        assert not await service.resolve_delivery_unknown(
            guild_id=100, job_id=job.id, actor_id=99,
            action="sent", confirmation="I_VERIFIED_DELIVERY",
        )
        await session.commit()

        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "succeeded"
        assert stored.delivery_resolution == "sent"
        assert stored.delivered_at is not None
        assert stored.delivery_resolved_by == 99
        assert stored.delivery_resolution_note == "Confirmed in destination channel."
        assert stored.delivery_started_at is None
        events = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.event_type == "scheduled_job_delivery_resolved",
            AuditLogEntry.guild_id == 100,
        ))).all())
        assert len(events) == 1
        assert events[0].actor_id == 99
        assert events[0].details["duplicate_risk_accepted"] is False


@pytest.mark.asyncio
async def test_delivery_unknown_manual_retry_requires_explicit_duplicate_risk(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        job = await SchedulerService(session).enqueue(
            guild_id=100, job_type="send_message",
            payload={"channel_id": 555, "content": "Announcement"},
            run_at=now - timedelta(minutes=1), created_by=42,
            max_attempts=1,
        )
        job.status = "delivery_unknown"
        job.attempts = 1
        job.delivery_started_at = now - timedelta(seconds=20)
        await session.commit()

        service = SchedulerService(session)
        assert not await service.resolve_delivery_unknown(
            guild_id=200, job_id=job.id, actor_id=99,
            action="retry", confirmation="I_ACCEPT_DUPLICATE_RISK",
        )
        with pytest.raises(SchedulerError, match="I_ACCEPT_DUPLICATE_RISK"):
            await service.resolve_delivery_unknown(
                guild_id=100, job_id=job.id, actor_id=99,
                action="retry", confirmation="I_VERIFIED_DELIVERY",
            )
        assert await service.resolve_delivery_unknown(
            guild_id=100, job_id=job.id, actor_id=99,
            action="retry", confirmation="I_ACCEPT_DUPLICATE_RISK",
            note="Destination inspected; no matching announcement found.",
            now=now,
        )
        await session.commit()

        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "queued"
        assert stored.attempts == 0
        assert stored.run_at == now
        assert stored.delivery_started_at is None
        assert stored.delivery_resolution == "retry"
        assert stored.delivery_resolved_by == 99
        assert stored.delivery_resolution_note.startswith("Destination inspected")
        events = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.event_type == "scheduled_job_delivery_resolved",
            AuditLogEntry.guild_id == 100,
        ))).all())
        assert len(events) == 1
        assert events[0].details["duplicate_risk_accepted"] is True


@pytest.mark.asyncio
async def test_terminal_job_cleanup_is_bounded_and_preserves_audit_history(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        old_jobs = []
        for status in ("succeeded", "failed", "cancelled", "rejected", "succeeded"):
            job = await service.enqueue(
                guild_id=100, job_type="reminder", payload={},
                run_at=now - timedelta(days=120),
            )
            job.status = status
            job.updated_at = now - timedelta(days=120)
            old_jobs.append(job)
        protected = []
        for status in ("delivery_unknown", "pending_approval", "running", "queued"):
            job = await service.enqueue(
                guild_id=100, job_type="reminder", payload={},
                run_at=now - timedelta(days=120),
            )
            job.status = status
            job.updated_at = now - timedelta(days=120)
            protected.append(job)
        recent = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now,
        )
        recent.status = "succeeded"
        recent.updated_at = now - timedelta(days=10)
        session.add(AuditLogEntry(
            guild_id=100, event_type="scheduled_job_completed",
            details={"job_id": old_jobs[0].id},
        ))
        await session.commit()

        async with session.begin():
            removed = await service.cleanup_terminal_jobs(
                batch_size=2, retention_days=90, now=now,
            )
        assert removed == 2
        remaining_old = list((await session.scalars(
            select(ScheduledJob).where(ScheduledJob.id.in_([job.id for job in old_jobs]))
        )).all())
        assert len(remaining_old) == 3
        assert all(job.status in {"cancelled", "rejected", "succeeded", "failed"} for job in remaining_old)
        for job in protected:
            assert await session.get(ScheduledJob, job.id) is not None
        assert (await session.get(ScheduledJob, recent.id)) is not None
        audit_count = await session.scalar(
            select(AuditLogEntry.id).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "scheduled_job_completed",
            )
        )
        assert audit_count is not None


@pytest.mark.asyncio
async def test_terminal_job_cleanup_validates_bounds(sessions):
    async with sessions() as session:
        service = SchedulerService(session)
        with pytest.raises(SchedulerError, match="batch size"):
            await service.cleanup_terminal_jobs(batch_size=501)
        with pytest.raises(SchedulerError, match="retention"):
            await service.cleanup_terminal_jobs(retention_days=6)


@pytest.mark.asyncio
async def test_health_summary_is_guild_scoped_and_reports_operational_states(sessions):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        due = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now - timedelta(minutes=2),
        )
        due.status = "queued"
        running = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now - timedelta(minutes=1),
        )
        running.status = "running"
        running.lease_expires_at = now - timedelta(seconds=10)
        unknown = await service.enqueue(
            guild_id=100, job_type="send_message", payload={},
            run_at=now - timedelta(minutes=5),
        )
        unknown.status = "delivery_unknown"
        approval = await service.enqueue(
            guild_id=100, job_type="send_message", payload={},
            run_at=now + timedelta(hours=1), requires_approval=True,
        )
        approval.created_at = now - timedelta(days=2)
        other_guild = await service.enqueue(
            guild_id=200, job_type="reminder", payload={},
            run_at=now - timedelta(days=1),
        )
        await session.commit()

        summary = await service.get_health_summary(guild_id=100, now=now)
        assert summary["total"] == 4
        assert summary["due_queued"] == 1
        assert summary["expired_running"] == 1
        assert summary["delivery_unknown"] == 1
        assert summary["status_counts"]["pending_approval"] == 1
        assert summary["status_counts"].get("queued") == 1
        assert summary["oldest_due_queued_at"] is not None
        assert summary["oldest_due_queued_at"].replace(tzinfo=UTC) == due.run_at
        assert summary["oldest_due_age_seconds"] == 120
        assert summary["oldest_pending_approval_at"] is not None
        assert summary["oldest_pending_approval_at"].replace(tzinfo=UTC) == approval.created_at
        assert summary["oldest_pending_approval_age_seconds"] == 172800
        assert other_guild.guild_id == 200


@pytest.mark.asyncio
async def test_health_summary_empty_guild_is_zeroed(sessions):
    async with sessions() as session:
        summary = await SchedulerService(session).get_health_summary(guild_id=999)
        assert summary["total"] == 0
        assert summary["due_queued"] == 0
        assert summary["expired_running"] == 0
        assert summary["delivery_unknown"] == 0
        assert summary["oldest_due_queued_at"] is None
        assert summary["oldest_due_age_seconds"] is None
        assert summary["oldest_pending_approval_age_seconds"] is None

@pytest.mark.asyncio
async def test_send_message_completion_requires_started_delivery_and_valid_message_id(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="send_message",
            payload={"channel_id": 55, "content": "Hello"},
            run_at=now - timedelta(seconds=1),
        )
        await session.commit()
        async with session.begin():
            claimed = (await service.claim_due(now=now))[0]
            token = claimed.lease_token
            assert not await service.complete(
                job_id=job.id, lease_token=token, delivered_message_id=700,
                now=now,
            )
            assert await service.mark_delivery_started(
                job_id=job.id, lease_token=token, now=now,
            )
            assert not await service.complete(
                job_id=job.id, lease_token=token, delivered_message_id=None,
                now=now,
            )
            with pytest.raises(SchedulerError, match="positive PostgreSQL BIGINT"):
                await service.complete(
                    job_id=job.id, lease_token=token, delivered_message_id=True,
                    now=now,
                )
            with pytest.raises(SchedulerError, match="positive PostgreSQL BIGINT"):
                await service.complete(
                    job_id=job.id, lease_token=token, delivered_message_id=0,
                    now=now,
                )
            with pytest.raises(SchedulerError, match="positive PostgreSQL BIGINT"):
                await service.complete(
                    job_id=job.id, lease_token=token,
                    delivered_message_id=9_223_372_036_854_775_808,
                    now=now,
                )
            assert await service.complete(
                job_id=job.id, lease_token=token, delivered_message_id=701,
                now=now,
            )
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "succeeded"
        assert stored.delivered_message_id == 701
        assert stored.delivered_at == now


@pytest.mark.asyncio
async def test_non_message_jobs_cannot_claim_message_delivery_metadata(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now - timedelta(seconds=1),
        )
        await session.commit()
        async with session.begin():
            claimed = (await service.claim_due(now=now))[0]
            with pytest.raises(SchedulerError, match="Only send_message"):
                await service.complete(
                    job_id=job.id, lease_token=claimed.lease_token,
                    delivered_message_id=777, now=now,
                )
            assert await service.complete(
                job_id=job.id, lease_token=claimed.lease_token, now=now,
            )
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "succeeded"
        assert stored.delivered_message_id is None


@pytest.mark.asyncio
async def test_only_started_send_message_jobs_can_be_marked_delivery_unknown(sessions):
    now = datetime.now(UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        message = await service.enqueue(
            guild_id=100, job_type="send_message",
            payload={"channel_id": 55, "content": "Hello"},
            run_at=now - timedelta(seconds=1),
        )
        other = await service.enqueue(
            guild_id=100, job_type="reminder", payload={},
            run_at=now - timedelta(seconds=1),
        )
        await session.commit()
        async with session.begin():
            claimed = await service.claim_due(now=now)
            by_id = {job.id: job for job in claimed}
            assert not await service.mark_delivery_unknown(
                job_id=message.id, lease_token=by_id[message.id].lease_token,
                error="ambiguous", now=now,
            )
            assert not await service.mark_delivery_unknown(
                job_id=other.id, lease_token=by_id[other.id].lease_token,
                error="ambiguous", now=now,
            )
            assert await service.mark_delivery_started(
                job_id=message.id, lease_token=by_id[message.id].lease_token,
                now=now,
            )
            assert await service.mark_delivery_unknown(
                job_id=message.id, lease_token=by_id[message.id].lease_token,
                error="ambiguous", now=now,
            )
        stored_message = await session.get(ScheduledJob, message.id)
        stored_other = await session.get(ScheduledJob, other.id)
        assert stored_message.status == "delivery_unknown"
        assert stored_other.status == "running"

@pytest.mark.parametrize(
    "kwargs",
    [
        {"guild_id": True},
        {"guild_id": 9_223_372_036_854_775_808},
        {"job_type": 42},
        {"job_type": "réminder"},
        {"created_by": True},
        {"created_by": 9_223_372_036_854_775_808},
        {"max_attempts": True},
        {"max_attempts": 21},
        {"idempotency_key": 12},
        {"idempotency_key": "   "},
        {"requires_approval": 1},
        {"run_at": datetime(2026, 12, 20, 12)},
        {"payload": {"not_finite": float("nan")}},
        {"payload": {"not_finite": float("inf")}},
    ],
)
@pytest.mark.asyncio
async def test_scheduler_enqueue_rejects_malformed_service_inputs_before_database_access(kwargs):
    service = SchedulerService(object())
    values = {
        "guild_id": 100,
        "job_type": "reminder",
        "payload": {},
        "run_at": datetime.now(UTC),
        "created_by": 42,
        "max_attempts": 5,
        "idempotency_key": "stable-key",
        "requires_approval": False,
    }
    values.update(kwargs)
    with pytest.raises(SchedulerError):
        await service.enqueue(**values)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"limit": True},
        {"limit": 101},
        {"lease_seconds": True},
        {"lease_seconds": 901},
        {"now": datetime(2026, 12, 20, 12)},
        {"now": "not-a-datetime"},
    ],
)
@pytest.mark.asyncio
async def test_scheduler_claim_rejects_malformed_options_before_database_access(kwargs):
    service = SchedulerService(object())
    with pytest.raises(SchedulerError):
        await service.claim_due(**kwargs)

@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.mark_delivery_started(job_id=True, lease_token="a" * 64),
        lambda service: service.mark_delivery_started(job_id=1, lease_token="short"),
        lambda service: service.mark_delivery_started(job_id=1, lease_token="A" * 64),
        lambda service: service.mark_delivery_started(
            job_id=1, lease_token="a" * 64, now=datetime(2026, 12, 20, 12)
        ),
        lambda service: service.mark_delivery_unknown(job_id=True, lease_token="a" * 64, error="x"),
        lambda service: service.mark_delivery_unknown(job_id=1, lease_token=None, error="x"),
        lambda service: service.complete(job_id=1, lease_token="a" * 63),
        lambda service: service.complete(
            job_id=1, lease_token="a" * 64, now=datetime(2026, 12, 20, 12)
        ),
        lambda service: service.fail(job_id=True, lease_token="a" * 64, error="x"),
        lambda service: service.fail(job_id=1, lease_token="not-a-token", error="x"),
    ],
)
@pytest.mark.asyncio
async def test_scheduler_lease_operations_reject_malformed_inputs_before_database_access(call):
    service = SchedulerService(object())
    with pytest.raises(SchedulerError):
        await call(service)

@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.review_request(
            guild_id=True, job_id=1, actor_id=9, approve=True,
        ),
        lambda service: service.review_request(
            guild_id=100, job_id=True, actor_id=9, approve=True,
        ),
        lambda service: service.review_request(
            guild_id=100, job_id=1, actor_id=True, approve=True,
        ),
        lambda service: service.review_request(
            guild_id=100, job_id=1, actor_id=9, approve=1,
        ),
        lambda service: service.review_request(
            guild_id=100, job_id=1, actor_id=9, approve=True, note=object(),
        ),
        lambda service: service.retry_failed(
            guild_id=100, job_id=True, actor_id=9,
            confirmation="I_CONFIRM_SAFE_RETRY",
        ),
        lambda service: service.retry_failed(
            guild_id=100, job_id=1, actor_id=9,
            confirmation=object(),
        ),
        lambda service: service.retry_failed(
            guild_id=100, job_id=1, actor_id=9,
            confirmation="I_CONFIRM_SAFE_RETRY", note=object(),
        ),
        lambda service: service.retry_failed(
            guild_id=100, job_id=1, actor_id=9,
            confirmation="I_CONFIRM_SAFE_RETRY", now=datetime(2026, 12, 20, 12),
        ),
        lambda service: service.resolve_delivery_unknown(
            guild_id=100, job_id=1, actor_id=9,
            action=[], confirmation="I_ACCEPT_DUPLICATE_RISK",
        ),
        lambda service: service.resolve_delivery_unknown(
            guild_id=100, job_id=1, actor_id=9,
            action="retry", confirmation=object(),
        ),
        lambda service: service.resolve_delivery_unknown(
            guild_id=100, job_id=1, actor_id=9,
            action="retry", confirmation="I_ACCEPT_DUPLICATE_RISK", note=object(),
        ),
        lambda service: service.resolve_delivery_unknown(
            guild_id=100, job_id=1, actor_id=9,
            action="retry", confirmation="I_ACCEPT_DUPLICATE_RISK",
            now=datetime(2026, 12, 20, 12),
        ),
        lambda service: service.cancel(
            guild_id=100, job_id=1, actor_id=9, allow_manage=1,
        ),
    ],
)
@pytest.mark.asyncio
async def test_scheduler_review_and_recovery_operations_validate_inputs_before_database_access(call):
    service = SchedulerService(object())
    with pytest.raises(SchedulerError):
        await call(service)

@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.list_pending_approvals(guild_id=True),
        lambda service: service.list_pending_approvals(guild_id=100, limit=True),
        lambda service: service.list_jobs(guild_id=True),
        lambda service: service.list_jobs(guild_id=100, created_by=True),
        lambda service: service.list_jobs(guild_id=100, limit=False),
        lambda service: service.get_health_summary(guild_id=True),
        lambda service: service.get_health_summary(
            guild_id=100, now=datetime(2026, 12, 20, 12)
        ),
        lambda service: service.get_job(guild_id=True, job_id=1),
        lambda service: service.get_job(guild_id=100, job_id=True),
        lambda service: service.cleanup_terminal_jobs(batch_size=True),
        lambda service: service.cleanup_terminal_jobs(retention_days=True),
        lambda service: service.cleanup_terminal_jobs(
            now=datetime(2026, 12, 20, 12)
        ),
    ],
)
@pytest.mark.asyncio
async def test_scheduler_listing_health_and_retention_validate_inputs_before_database_access(call):
    service = SchedulerService(object())
    with pytest.raises(SchedulerError):
        await call(service)

@pytest.mark.parametrize(
    "job_type",
    [
        "send_message", "moderation_action", "channel_action", "massban_execute", "role_action",
        "structure_restore", "security_action", "voice_test",
        "community_poll_create", "community_giveaway_create", "ticket_close",
    ],
)
@pytest.mark.asyncio
async def test_started_external_effect_job_cannot_be_replayed_after_lease_expiry(sessions, job_type):
    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100,
            job_type=job_type,
            payload={"channel_id": 55, "content": "Avoid duplicate"},
            run_at=now - timedelta(seconds=1),
            max_attempts=3,
        )
        await session.commit()

        async with session.begin():
            claimed = (await service.claim_due(now=now, lease_seconds=30))[0]
            assert await service.mark_delivery_started(
                job_id=job.id, lease_token=claimed.lease_token, now=now,
            )
            assert not await service.fail(
                job_id=job.id, lease_token=claimed.lease_token,
                error="ambiguous external action error", now=now,
            )

        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "running"
        assert stored.delivery_started_at == now
        assert stored.lease_token == claimed.lease_token
        assert stored.attempts == 1

        async with session.begin():
            assert await service.claim_due(now=now + timedelta(seconds=31)) == []
        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "delivery_unknown"
        assert stored.attempts == 1
        assert stored.lease_token is None
        events = list((await session.scalars(select(AuditLogEntry).where(
            AuditLogEntry.guild_id == 100,
            AuditLogEntry.event_type == "scheduled_job_delivery_unknown",
            AuditLogEntry.details["job_id"].as_integer() == job.id,
        ))).all())
        assert len(events) == 1
        assert events[0].details["reason"] == "worker_lease_expired"



@pytest.mark.asyncio
async def test_terminal_external_action_failure_ignores_remaining_attempts(sessions):
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        job = await service.enqueue(
            guild_id=100,
            job_type="channel_action",
            payload={"channel_id": 55, "action": "slowmode"},
            run_at=now - timedelta(seconds=1),
            max_attempts=5,
        )
        await session.commit()

        async with session.begin():
            claimed = (await service.claim_due(now=now))[0]
            assert await service.mark_delivery_started(
                job_id=job.id, lease_token=claimed.lease_token, now=now,
            )
            assert await service.fail(
                job_id=job.id,
                lease_token=claimed.lease_token,
                error="Definite Discord 403 rejection",
                now=now,
                terminal=True,
            )

        stored = await session.get(ScheduledJob, job.id)
        assert stored.status == "failed"
        assert stored.attempts == 1
        assert stored.delivery_started_at is None
        async with session.begin():
            assert await service.claim_due(now=now + timedelta(seconds=1)) == []


@pytest.mark.asyncio
async def test_delivery_unknown_resolution_action_matches_job_type(sessions):
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    async with sessions() as session:
        service = SchedulerService(session)
        action_job = await service.enqueue(
            guild_id=100,
            job_type="channel_action",
            payload={"channel_id": 55, "action": "lock"},
            run_at=now,
        )
        action_job.status = "delivery_unknown"
        action_job.delivery_started_at = now
        message_job = await service.enqueue(
            guild_id=100,
            job_type="send_message",
            payload={"channel_id": 56, "content": "Hello"},
            run_at=now,
        )
        message_job.status = "delivery_unknown"
        message_job.delivery_started_at = now
        await session.commit()

        with pytest.raises(SchedulerError, match="External-action jobs must be resolved"):
            await service.resolve_delivery_unknown(
                guild_id=100,
                job_id=action_job.id,
                actor_id=99,
                action="sent",
                confirmation="I_VERIFIED_DELIVERY",
            )
        with pytest.raises(SchedulerError, match="Message jobs must be resolved"):
            await service.resolve_delivery_unknown(
                guild_id=100,
                job_id=message_job.id,
                actor_id=99,
                action="applied",
                confirmation="I_VERIFIED_ACTION_APPLIED",
            )
        assert (await session.get(ScheduledJob, action_job.id)).status == "delivery_unknown"
        assert (await session.get(ScheduledJob, message_job.id)).status == "delivery_unknown"
