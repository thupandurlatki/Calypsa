"""Durable database-backed scheduler primitives.

Workers must dispatch only explicitly registered job types. This module never
executes payloads or imports code based on database values.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, ScheduledJob

MAX_PAYLOAD_BYTES = 64 * 1024
MAX_JOB_TYPE_LENGTH = 50
MAX_IDEMPOTENCY_KEY_LENGTH = 100
MAX_RETRY_DELAY_SECONDS = 6 * 60 * 60
EXTERNAL_EFFECT_JOB_TYPES = frozenset({
    "send_message", "moderation_action", "channel_action", "massban_execute",
    "role_action", "structure_restore", "security_action", "voice_test",
    "community_poll_create", "community_giveaway_create", "ticket_close",
})


MAX_POSTGRES_BIGINT = 9_223_372_036_854_775_807
MAX_POSTGRES_INTEGER = 2_147_483_647


def _positive_integer(value: object, field: str, *, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise SchedulerError(
            f"{field} must be a positive integer no greater than {maximum}."
        )
    return value


def _aware_datetime(value: object, field: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise SchedulerError(f"{field} must be a timezone-aware datetime.")
    return value.astimezone(UTC)


def _lease_inputs(
    job_id: object, lease_token: object, now: datetime | None,
) -> datetime:
    _positive_integer(job_id, "Job ID", maximum=MAX_POSTGRES_INTEGER)
    if not isinstance(lease_token, str) or re.fullmatch(r"[0-9a-f]{64}", lease_token) is None:
        raise SchedulerError("Lease token must be a 64-character lowercase hexadecimal token.")
    return datetime.now(UTC) if now is None else _aware_datetime(now, "Lease operation time")


def _safe_error(value: str) -> str:
    """Remove common credential formats before persisting worker diagnostics."""
    safe = str(value)
    # Exception messages from database and HTTP clients can include complete
    # connection URLs. Strip URL userinfo (including percent-encoded passwords)
    # while retaining the scheme, host, port and database/path for diagnosis.
    safe = re.sub(
        r"(?i)\\b([a-z][a-z0-9+.-]*://)[^\\s/?#@]+@",
        r"\\1[REDACTED]@",
        safe,
    )
    safe = re.sub(r"github_pat_[A-Za-z0-9_]+", "[REDACTED]", safe)
    safe = re.sub(r"gh[pousr]_[A-Za-z0-9]{20,}", "[REDACTED]", safe)
    safe = re.sub(r"[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,}", "[REDACTED]", safe)
    safe = re.sub(
        r"(?i)(token|authorization|password|secret|api[_-]?key)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        safe,
    )
    return safe[:1000]

class SchedulerError(ValueError):
    """Raised when a scheduled job operation is invalid or unauthorized."""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_schedule_time(value: str, *, now: datetime | None = None) -> datetime:
    """Parse an explicit ISO-8601 timestamp with timezone and enforce safe bounds."""
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise SchedulerError(
            "Use an ISO-8601 timestamp with timezone, for example 2026-12-21T18:30:00+07:00."
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SchedulerError("The scheduled time must include a timezone offset.")
    scheduled = _utc(parsed)
    current = _utc(now or datetime.now(UTC))
    if scheduled < current + timedelta(seconds=30):
        raise SchedulerError("Scheduled time must be at least 30 seconds in the future.")
    if scheduled > current + timedelta(days=365):
        raise SchedulerError("Scheduled time cannot be more than 365 days in the future.")
    return scheduled


class SchedulerService:
    """Creates and leases durable jobs; callers own transaction boundaries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def enqueue(
        self,
        *,
        guild_id: int,
        job_type: str,
        payload: dict[str, object],
        run_at: datetime,
        created_by: int | None = None,
        max_attempts: int = 5,
        idempotency_key: str | None = None,
        requires_approval: bool = False,
    ) -> ScheduledJob:
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        if (
            not isinstance(job_type, str)
            or not job_type
            or len(job_type) > MAX_JOB_TYPE_LENGTH
            or not job_type.isascii()
            or not job_type.replace("_", "").isalnum()
        ):
            raise SchedulerError("Invalid job type.")
        if not isinstance(run_at, datetime) or run_at.utcoffset() is None:
            raise SchedulerError("Scheduled run time must be a timezone-aware datetime.")
        if created_by is not None:
            _positive_integer(created_by, "Creator ID", maximum=MAX_POSTGRES_BIGINT)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 20:
            raise SchedulerError("Maximum attempts must be between 1 and 20.")
        if not isinstance(requires_approval, bool):
            raise SchedulerError("Approval requirement must be a boolean.")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > MAX_IDEMPOTENCY_KEY_LENGTH
        ):
            raise SchedulerError("Idempotency key must contain 1–100 characters.")
        if not isinstance(payload, dict):
            raise SchedulerError("Job payload must be an object.")
        try:
            payload_size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise SchedulerError("Job payload must contain JSON-compatible values.") from exc
        if payload_size > MAX_PAYLOAD_BYTES:
            raise SchedulerError("Job payload exceeds the 64 KiB limit.")
        job = ScheduledJob(
            guild_id=guild_id,
            job_type=job_type,
            payload=payload,
            status="pending_approval" if requires_approval else "queued",
            run_at=_utc(run_at),
            max_attempts=max_attempts,
            idempotency_key=idempotency_key,
            created_by=created_by,
        )
        self.session.add(job)
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="scheduled_job_requested" if requires_approval else "scheduled_job_created",
            actor_id=created_by,
            channel_id=payload.get("channel_id") if isinstance(payload.get("channel_id"), int) else None,
            details={"job_id": job.id, "job_type": job_type, "status": job.status},
        ))
        await self.session.flush()
        return job

    async def claim_due(
        self,
        *,
        limit: int = 10,
        lease_seconds: int = 60,
        now: datetime | None = None,
    ) -> list[ScheduledJob]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SchedulerError("Claim limit must be an integer between 1 and 100.")
        if type(lease_seconds) is not int or not 10 <= lease_seconds <= 900:
            raise SchedulerError("Lease duration must be an integer between 10 and 900 seconds.")
        current = datetime.now(UTC) if now is None else _aware_datetime(now, "Claim time")
        # Once any registered external-effect handler crosses its durable
        # side-effect boundary, lease expiry is ambiguous: the worker may have
        # crashed after the remote service applied the change. Never replay it.
        uncertain = list((await self.session.scalars(
            select(ScheduledJob).where(
                ScheduledJob.status == "running",
                ScheduledJob.job_type.in_(EXTERNAL_EFFECT_JOB_TYPES),
                ScheduledJob.delivery_started_at.is_not(None),
                ScheduledJob.lease_expires_at <= current,
            ).with_for_update(skip_locked=True)
        )).all())
        for job in uncertain:
            job.status = "delivery_unknown"
            job.lease_token = None
            job.lease_expires_at = None
            job.last_error = "Worker lease expired after external action started; outcome is unknown."
            self.session.add(AuditLogEntry(
                guild_id=job.guild_id,
                event_type="scheduled_job_delivery_unknown",
                actor_id=None,
                channel_id=job.payload.get("channel_id") if isinstance(job.payload.get("channel_id"), int) else None,
                details={"job_id": job.id, "reason": "worker_lease_expired"},
            ))
        await self.session.flush()
        exhausted = list((await self.session.scalars(
            select(ScheduledJob).where(
                ScheduledJob.status == "running",
                ScheduledJob.lease_expires_at <= current,
                ScheduledJob.attempts >= ScheduledJob.max_attempts,
            ).with_for_update(skip_locked=True)
        )).all())
        for job in exhausted:
            job.status = "failed"
            job.lease_token = None
            job.lease_expires_at = None
            job.last_error = "Worker lease expired after maximum attempts."
            self.session.add(AuditLogEntry(
                guild_id=job.guild_id,
                event_type="scheduled_job_failed",
                actor_id=None,
                channel_id=job.payload.get("channel_id") if type(job.payload.get("channel_id")) is int else None,
                details={
                    "job_id": job.id,
                    "job_type": job.job_type,
                    "attempts": job.attempts,
                    "max_attempts": job.max_attempts,
                    "reason": "worker_lease_expired",
                },
            ))
        await self.session.flush()
        statement = (
            select(ScheduledJob)
            .where(
                ScheduledJob.attempts < ScheduledJob.max_attempts,
                or_(
                    (ScheduledJob.status == "queued") & (ScheduledJob.run_at <= current),
                    (ScheduledJob.status == "running")
                    & (ScheduledJob.lease_expires_at <= current)
                    & or_(
                        ScheduledJob.job_type.notin_(EXTERNAL_EFFECT_JOB_TYPES),
                        ScheduledJob.delivery_started_at.is_(None),
                    ),
                ),
            )
            .order_by(ScheduledJob.run_at.asc(), ScheduledJob.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        jobs = list((await self.session.scalars(statement)).all())
        for job in jobs:
            recovering_expired_lease = job.status == "running"
            job.status = "running"
            job.attempts += 1
            job.lease_token = secrets.token_hex(32)
            job.lease_expires_at = current + timedelta(seconds=lease_seconds)
            if recovering_expired_lease:
                self.session.add(AuditLogEntry(
                    guild_id=job.guild_id,
                    event_type="scheduled_job_lease_reclaimed",
                    actor_id=None,
                    channel_id=job.payload.get("channel_id") if type(job.payload.get("channel_id")) is int else None,
                    details={
                        "job_id": job.id,
                        "job_type": job.job_type,
                        "attempts": job.attempts,
                        "max_attempts": job.max_attempts,
                    },
                ))
        await self.session.flush()
        return jobs

    async def mark_delivery_started(
        self, *, job_id: int, lease_token: str, now: datetime | None = None
    ) -> bool:
        """Persist the external side-effect boundary before a non-repeatable external action."""
        current = _lease_inputs(job_id, lease_token, now)
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.id == job_id,
                ScheduledJob.job_type.in_(EXTERNAL_EFFECT_JOB_TYPES),
                ScheduledJob.status == "running",
                ScheduledJob.lease_token == lease_token,
                ScheduledJob.lease_expires_at > current,
            ).with_for_update()
        )
        if job is None or job.delivery_started_at is not None:
            return False
        job.delivery_started_at = current
        await self.session.flush()
        return True

    async def mark_delivery_unknown(
        self, *, job_id: int, lease_token: str, error: str,
        now: datetime | None = None,
    ) -> bool:
        """Stop automatic retries when an external effect may have been applied."""
        current = _lease_inputs(job_id, lease_token, now)
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.id == job_id,
                ScheduledJob.job_type.in_(EXTERNAL_EFFECT_JOB_TYPES),
                ScheduledJob.status == "running",
                ScheduledJob.lease_token == lease_token,
                ScheduledJob.lease_expires_at > current,
                ScheduledJob.delivery_started_at.is_not(None),
            ).with_for_update()
        )
        if job is None:
            return False
        job.status = "delivery_unknown"
        job.lease_token = None
        job.lease_expires_at = None
        job.last_error = _safe_error(error or "External delivery outcome is unknown.")
        self.session.add(AuditLogEntry(
            guild_id=job.guild_id,
            event_type="scheduled_job_delivery_unknown",
            actor_id=None,
            channel_id=job.payload.get("channel_id") if isinstance(job.payload.get("channel_id"), int) else None,
            details={"job_id": job.id, "reason": "ambiguous_external_error"},
        ))
        await self.session.flush()
        return True

    async def complete(
        self, *, job_id: int, lease_token: str, delivered_message_id: int | None = None,
        now: datetime | None = None,
    ) -> bool:
        current = _lease_inputs(job_id, lease_token, now)
        if delivered_message_id is not None and (
            type(delivered_message_id) is not int
            or not 1 <= delivered_message_id <= 9_223_372_036_854_775_807
        ):
            raise SchedulerError("Delivered message ID must be a positive PostgreSQL BIGINT.")
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.id == job_id,
                ScheduledJob.status == "running",
                ScheduledJob.lease_token == lease_token,
                ScheduledJob.lease_expires_at > current,
            ).with_for_update()
        )
        if job is None:
            return False
        if job.job_type == "send_message" and (
            job.delivery_started_at is None or delivered_message_id is None
        ):
            return False
        if job.job_type != "send_message" and delivered_message_id is not None:
            raise SchedulerError("Only send_message jobs can store a delivered message ID.")
        job.status = "succeeded"
        job.lease_token = None
        job.lease_expires_at = None
        job.last_error = None
        if delivered_message_id is not None:
            job.delivered_message_id = delivered_message_id
            job.delivered_at = current
        self.session.add(AuditLogEntry(
            guild_id=job.guild_id,
            event_type="scheduled_job_delivered" if job.job_type == "send_message" else "scheduled_job_completed",
            actor_id=None,
            channel_id=job.payload.get("channel_id") if isinstance(job.payload.get("channel_id"), int) else None,
            details={"job_id": job.id, "message_id": delivered_message_id},
        ))
        await self.session.flush()
        return True

    async def fail(
        self,
        *,
        job_id: int,
        lease_token: str,
        error: str,
        now: datetime | None = None,
        terminal: bool = False,
    ) -> bool:
        current = _lease_inputs(job_id, lease_token, now)
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.id == job_id,
                ScheduledJob.status == "running",
                ScheduledJob.lease_token == lease_token,
                ScheduledJob.lease_expires_at > current,
            ).with_for_update()
        )
        if job is None:
            return False
        # Once a Discord send crossed its durable side-effect boundary, a generic
        # failure must never requeue it. The worker must resolve it as unknown.
        if type(terminal) is not bool:
            raise SchedulerError("Terminal failure flag must be boolean.")
        if job.job_type in EXTERNAL_EFFECT_JOB_TYPES and job.delivery_started_at is not None and not terminal:
            return False
        job.last_error = _safe_error(error or "Unknown job failure")
        job.delivery_started_at = None
        job.lease_token = None
        job.lease_expires_at = None
        if terminal or job.attempts >= job.max_attempts:
            job.status = "failed"
            event_type = "scheduled_job_failed"
        else:
            job.status = "queued"
            delay = min(30 * (2 ** (job.attempts - 1)), MAX_RETRY_DELAY_SECONDS)
            job.run_at = current + timedelta(seconds=delay)
            event_type = "scheduled_job_retry_scheduled"
        details: dict[str, object] = {
            "job_id": job.id,
            "job_type": job.job_type,
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
        }
        if job.status == "queued":
            details["retry_at"] = job.run_at.isoformat()
        self.session.add(AuditLogEntry(
            guild_id=job.guild_id,
            event_type=event_type,
            actor_id=None,
            channel_id=job.payload.get("channel_id") if type(job.payload.get("channel_id")) is int else None,
            details=details,
        ))
        await self.session.flush()
        return True

    async def review_request(
        self, *, guild_id: int, job_id: int, actor_id: int,
        approve: bool, note: str | None = None,
    ) -> bool:
        """Approve or reject a pending request; requester self-approval is forbidden."""
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        _positive_integer(job_id, "Job ID", maximum=MAX_POSTGRES_INTEGER)
        _positive_integer(actor_id, "Actor ID", maximum=MAX_POSTGRES_BIGINT)
        if not isinstance(approve, bool):
            raise SchedulerError("Approval decision must be a boolean.")
        if note is not None and not isinstance(note, str):
            raise SchedulerError("Review note must be a string or None.")
        clean_note = (note or "").strip() or None
        if clean_note is not None and len(clean_note) > 500:
            raise SchedulerError("Review notes must be 500 characters or fewer.")
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.id == job_id,
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "pending_approval",
            ).with_for_update()
        )
        if job is None or job.created_by == actor_id:
            return False
        job.status = "queued" if approve else "rejected"
        job.reviewed_by = actor_id
        job.reviewed_at = datetime.now(UTC)
        job.review_note = clean_note
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="scheduled_job_approved" if approve else "scheduled_job_rejected",
            actor_id=actor_id,
            target_id=job.created_by,
            channel_id=job.payload.get("channel_id") if isinstance(job.payload.get("channel_id"), int) else None,
            details={"job_id": job.id, "job_type": job.job_type},
        ))
        await self.session.flush()
        return True

    async def list_pending_approvals(self, *, guild_id: int, limit: int = 20) -> list[ScheduledJob]:
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SchedulerError("List limit must be between 1 and 100.")
        result = await self.session.scalars(
            select(ScheduledJob).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "pending_approval",
            ).order_by(ScheduledJob.created_at.asc(), ScheduledJob.id.asc()).limit(limit)
        )
        return list(result.all())

    async def list_jobs(
        self, *, guild_id: int, created_by: int | None = None, limit: int = 20
    ) -> list[ScheduledJob]:
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        if created_by is not None:
            _positive_integer(created_by, "Creator ID", maximum=MAX_POSTGRES_BIGINT)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SchedulerError("List limit must be an integer between 1 and 100.")
        statement = select(ScheduledJob).where(ScheduledJob.guild_id == guild_id)
        if created_by is not None:
            statement = statement.where(ScheduledJob.created_by == created_by)
        result = await self.session.scalars(
            statement.order_by(ScheduledJob.run_at.asc(), ScheduledJob.id.asc()).limit(limit)
        )
        return list(result.all())

    async def get_health_summary(self, *, guild_id: int, now: datetime | None = None) -> dict[str, object]:
        """Return aggregate operational health for one guild, without exposing payloads."""
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        current = datetime.now(UTC) if now is None else _aware_datetime(now, "Health snapshot time")
        rows = await self.session.execute(
            select(ScheduledJob.status, func.count(ScheduledJob.id))
            .where(ScheduledJob.guild_id == guild_id)
            .group_by(ScheduledJob.status)
        )
        counts = {str(status): int(count) for status, count in rows.all()}
        due_queued = await self.session.scalar(
            select(func.count(ScheduledJob.id)).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "queued",
                ScheduledJob.run_at <= current,
            )
        )
        expired_running = await self.session.scalar(
            select(func.count(ScheduledJob.id)).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "running",
                ScheduledJob.lease_expires_at <= current,
            )
        )
        oldest_queued = await self.session.scalar(
            select(func.min(ScheduledJob.run_at)).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "queued",
            )
        )
        oldest_due_queued = await self.session.scalar(
            select(func.min(ScheduledJob.run_at)).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "queued",
                ScheduledJob.run_at <= current,
            )
        )
        oldest_approval = await self.session.scalar(
            select(func.min(ScheduledJob.created_at)).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.status == "pending_approval",
            )
        )
        due_age = (
            max(0, int((current - _utc(oldest_due_queued)).total_seconds()))
            if oldest_due_queued is not None else None
        )
        approval_age = (
            max(0, int((current - _utc(oldest_approval)).total_seconds()))
            if oldest_approval is not None else None
        )
        return {
            "status_counts": counts,
            "total": sum(counts.values()),
            "due_queued": int(due_queued or 0),
            "expired_running": int(expired_running or 0),
            "oldest_queued_at": oldest_queued,
            "oldest_due_queued_at": oldest_due_queued,
            "oldest_due_age_seconds": due_age,
            "oldest_pending_approval_at": oldest_approval,
            "oldest_pending_approval_age_seconds": approval_age,
            "delivery_unknown": counts.get("delivery_unknown", 0),
        }

    async def get_job(self, *, guild_id: int, job_id: int) -> ScheduledJob | None:
        """Fetch one job without allowing cross-guild enumeration."""
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        _positive_integer(job_id, "Job ID", maximum=MAX_POSTGRES_INTEGER)
        return await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.id == job_id,
            )
        )

    async def retry_failed(
        self, *, guild_id: int, job_id: int, actor_id: int,
        confirmation: str, note: str = "", now: datetime | None = None,
    ) -> bool:
        """Requeue a terminal failed job only after an operator confirms it is safe."""
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        _positive_integer(job_id, "Job ID", maximum=MAX_POSTGRES_INTEGER)
        _positive_integer(actor_id, "Actor ID", maximum=MAX_POSTGRES_BIGINT)
        if not isinstance(confirmation, str) or confirmation != "I_CONFIRM_SAFE_RETRY":
            raise SchedulerError("Explicit confirmation required: I_CONFIRM_SAFE_RETRY.")
        if not isinstance(note, str):
            raise SchedulerError("Retry note must be a string.")
        clean_note = note.strip() or None
        if clean_note:
            clean_note = _safe_error(clean_note)
        if clean_note and len(clean_note) > 500:
            raise SchedulerError("Retry notes must be 500 characters or fewer.")
        current = datetime.now(UTC) if now is None else _aware_datetime(now, "Retry time")
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.id == job_id,
                ScheduledJob.status == "failed",
                ScheduledJob.delivery_started_at.is_(None),
            ).with_for_update()
        )
        if job is None:
            return False
        job.status = "queued"
        job.attempts = 0
        job.run_at = current
        job.lease_token = None
        job.lease_expires_at = None
        job.delivery_started_at = None
        job.delivered_message_id = None
        job.delivered_at = None
        job.last_error = None
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="scheduled_job_manually_retried",
            actor_id=actor_id,
            channel_id=job.payload.get("channel_id") if isinstance(job.payload.get("channel_id"), int) else None,
            details={
                "job_id": job.id,
                "job_type": job.job_type,
                "note": clean_note,
                "confirmation": "I_CONFIRM_SAFE_RETRY",
            },
        ))
        await self.session.flush()
        return True

    async def resolve_delivery_unknown(
        self, *, guild_id: int, job_id: int, actor_id: int,
        action: str, confirmation: str, note: str = "",
        now: datetime | None = None,
    ) -> bool:
        """Resolve an ambiguous external-action outcome after human inspection."""
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        _positive_integer(job_id, "Job ID", maximum=MAX_POSTGRES_INTEGER)
        _positive_integer(actor_id, "Actor ID", maximum=MAX_POSTGRES_BIGINT)
        if not isinstance(action, str) or action not in {"sent", "retry", "applied", "not_applied"}:
            raise SchedulerError("Choose a valid external-action resolution.")
        expected = {
            "sent": "I_VERIFIED_DELIVERY",
            "retry": "I_ACCEPT_DUPLICATE_RISK",
            "applied": "I_VERIFIED_ACTION_APPLIED",
            "not_applied": "I_VERIFIED_ACTION_NOT_APPLIED",
        }[action]
        if not isinstance(confirmation, str) or confirmation != expected:
            raise SchedulerError(f"Explicit confirmation required: {expected}.")
        if not isinstance(note, str):
            raise SchedulerError("Resolution note must be a string.")
        clean_note = note.strip() or None
        if clean_note:
            clean_note = _safe_error(clean_note)
        if clean_note and len(clean_note) > 500:
            raise SchedulerError("Resolution notes must be 500 characters or fewer.")
        current = datetime.now(UTC) if now is None else _aware_datetime(now, "Resolution time")
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.guild_id == guild_id,
                ScheduledJob.id == job_id,
                ScheduledJob.status == "delivery_unknown",
                ScheduledJob.job_type.in_(EXTERNAL_EFFECT_JOB_TYPES),
            ).with_for_update()
        )
        if job is None:
            return False
        if job.job_type == "send_message" and action not in {"sent", "retry"}:
            raise SchedulerError("Message jobs must be resolved with sent or retry.")
        if job.job_type != "send_message" and action not in {"applied", "not_applied"}:
            raise SchedulerError("External-action jobs must be resolved with applied or not_applied.")
        if action in {"sent", "applied"}:
            job.status = "succeeded"
            job.last_error = None
            job.delivered_at = current
        else:
            job.status = "queued"
            job.attempts = 0
            job.run_at = current
            job.last_error = (
                "Manually re-queued after an operator accepted duplicate-delivery risk."
                if action == "retry"
                else "Manually re-queued after an operator verified the external action was not applied."
            )
        job.lease_token = None
        job.lease_expires_at = None
        job.delivery_started_at = None
        job.delivered_message_id = None
        if action in {"retry", "not_applied"}:
            job.delivered_at = None
        job.delivery_resolved_by = actor_id
        job.delivery_resolved_at = current
        job.delivery_resolution = action
        job.delivery_resolution_note = clean_note
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type=("scheduled_job_delivery_resolved" if job.job_type == "send_message" else "scheduled_job_external_action_resolved"),
            actor_id=actor_id,
            channel_id=job.payload.get("channel_id") if isinstance(job.payload.get("channel_id"), int) else None,
            details={
                "job_id": job.id,
                "resolution": action,
                "duplicate_risk_accepted": action == "retry",
                "verified_not_applied": action == "not_applied",
                "note": clean_note,
            },
        ))
        await self.session.flush()
        return True

    async def cleanup_terminal_jobs(
        self, *, batch_size: int = 100, retention_days: int = 90,
        now: datetime | None = None,
    ) -> int:
        """Delete a bounded batch of old terminal jobs, preserving audit history.

        Delivery-unknown jobs are deliberately excluded because they require
        explicit operator review. Pending approvals and running/queued jobs are
        never eligible for retention cleanup.
        """
        if type(batch_size) is not int or not 1 <= batch_size <= 500:
            raise SchedulerError("Cleanup batch size must be an integer between 1 and 500.")
        if type(retention_days) is not int or not 7 <= retention_days <= 3650:
            raise SchedulerError("Job retention must be an integer between 7 and 3650 days.")
        current = datetime.now(UTC) if now is None else _aware_datetime(now, "Cleanup time")
        cutoff = current - timedelta(days=retention_days)
        eligible_statuses = ("succeeded", "failed", "cancelled", "rejected")
        eligible_ids = select(ScheduledJob.id).where(
            ScheduledJob.status.in_(eligible_statuses),
            ScheduledJob.updated_at <= cutoff,
        ).order_by(ScheduledJob.updated_at.asc(), ScheduledJob.id.asc()).limit(batch_size)
        result = await self.session.execute(
            delete(ScheduledJob)
            .where(ScheduledJob.id.in_(eligible_ids))
            .execution_options(synchronize_session=False)
        )
        return max(0, int(result.rowcount or 0))

    async def cancel(
        self, *, guild_id: int, job_id: int, actor_id: int, allow_manage: bool = False
    ) -> bool:
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        _positive_integer(job_id, "Job ID", maximum=MAX_POSTGRES_INTEGER)
        _positive_integer(actor_id, "Actor ID", maximum=MAX_POSTGRES_BIGINT)
        if not isinstance(allow_manage, bool):
            raise SchedulerError("Manage override must be a boolean.")
        ownership = ScheduledJob.created_by == actor_id
        if allow_manage:
            ownership = or_(ownership, ScheduledJob.guild_id == guild_id)
        job = await self.session.scalar(
            select(ScheduledJob).where(
                ScheduledJob.id == job_id,
                ScheduledJob.guild_id == guild_id,
                ownership,
                ScheduledJob.status.in_(("queued", "pending_approval")),
            ).with_for_update()
        )
        if job is None:
            return False
        job.status = "cancelled"
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="scheduled_job_cancelled",
            actor_id=actor_id, details={"job_id": job.id, "job_type": job.job_type},
        ))
        await self.session.flush()
        return True
