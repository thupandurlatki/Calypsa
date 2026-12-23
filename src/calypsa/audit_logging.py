"""Persistent, privacy-conscious Discord event audit logging."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from collections import deque

import discord
from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import (
    AuditLogEntry, AuditNotificationAttempt, AuditNotificationOutbox,
    GuildAuditSettings, ModerationCase, SecurityIncident,
)

log = logging.getLogger(__name__)


class AuditNotificationDispatcher:
    """Bounded, serialized audit-message delivery outside event handlers."""

    def __init__(self, *, max_queue_size: int = 500, min_interval: float = 1.0) -> None:
        self._queue: asyncio.Queue[tuple[discord.TextChannel, discord.Embed]] = asyncio.Queue(
            maxsize=max(1, int(max_queue_size))
        )
        self.min_interval = max(0.0, float(min_interval))
        self.dropped = 0
        self.enqueued = 0
        self.peak_pending = 0
        self.delivered = 0
        self.failed = 0
        self.retry_attempts = 0
        self.retry_exhausted = 0
        self.shutdown_drain_timeouts = 0
        self.shutdown_abandoned_pending = 0
        self.shutdown_interrupted_in_flight = 0
        self.in_flight = 0
        self.in_flight_started_at: float | None = None
        self._pending_enqueued_at: deque[float] = deque()
        self._queue_wait_samples: deque[tuple[float, float]] = deque(maxlen=100)
        self._delivery_duration_samples: deque[tuple[float, float]] = deque(maxlen=100)
        self.max_delivery_attempts = 3
        self.retry_base_seconds = 1.0
        self.retry_max_seconds = 10.0
        self.delivery_timeout_seconds = 30.0
        self.delivery_timeouts = 0
        self.last_failure_category: str | None = None
        self.last_failure_channel_id: int | None = None
        self.last_failure_at: str | None = None
        self.worker_restarts = 0

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    @property
    def capacity(self) -> int:
        """Return the configured maximum number of queued notifications."""
        return self._queue.maxsize

    @property
    def oldest_pending_age_seconds(self) -> int:
        """Return the age of the oldest queued notification, or zero when empty."""
        if not self._pending_enqueued_at:
            return 0
        oldest = self._pending_enqueued_at[0]
        return max(0, int(time.monotonic() - oldest))

    @property
    def in_flight_age_seconds(self) -> int:
        """Return the age of the currently delivering notification, or zero."""
        if self.in_flight_started_at is None:
            return 0
        return max(0, int(time.monotonic() - self.in_flight_started_at))

    @staticmethod
    def _latency_metrics(samples: deque[tuple[float, float]]) -> tuple[int, float | str, float | str]:
        cutoff = time.monotonic() - 60.0
        recent = [duration for timestamp, duration in samples if timestamp >= cutoff]
        if not recent:
            return 0, "n/a", "n/a"
        return len(recent), round(sum(recent) / len(recent), 2), round(max(recent), 2)

    @property
    def queue_wait_metrics(self) -> tuple[int, float | str, float | str]:
        """Return recent queue-wait sample count, average and maximum in milliseconds."""
        return self._latency_metrics(self._queue_wait_samples)

    @property
    def delivery_duration_metrics(self) -> tuple[int, float | str, float | str]:
        """Return recent delivery-duration sample count, average and maximum in milliseconds."""
        return self._latency_metrics(self._delivery_duration_samples)

    def _record_failure(self, channel: discord.TextChannel, category: str) -> None:
        """Keep the latest bounded, non-sensitive delivery failure diagnostic."""
        self.last_failure_category = category[:50]
        self.last_failure_channel_id = int(channel.id)
        self.last_failure_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def enqueue(self, channel: discord.TextChannel, embed: discord.Embed) -> bool:
        try:
            self._queue.put_nowait((channel, embed))
            self._pending_enqueued_at.append(time.monotonic())
            self.enqueued += 1
            self.peak_pending = max(self.peak_pending, self.pending)
            return True
        except asyncio.QueueFull:
            self.dropped += 1
            log.warning(
                "Audit notification queue is full; notification was dropped (total dropped: %d).",
                self.dropped,
            )
            return False

    def record_shutdown_drain_timeout(self) -> tuple[int, int]:
        """Record queued and active notifications left when graceful shutdown expires."""
        pending = self.pending
        in_flight = self.in_flight
        self.shutdown_drain_timeouts += 1
        self.shutdown_abandoned_pending += pending
        self.shutdown_interrupted_in_flight += in_flight
        return pending, in_flight

    async def drain(self, timeout: float = 5.0) -> None:
        """Wait briefly for pending notifications to finish during shutdown."""
        await asyncio.wait_for(self._queue.join(), timeout=max(0.0, float(timeout)))

    async def run_supervised(self, restart_delay: float = 1.0) -> None:
        """Keep the dispatcher alive after unexpected worker exits."""
        delay = max(0.1, float(restart_delay))
        while True:
            try:
                await self.run()
                self.worker_restarts += 1
                log.error(
                    "Audit notification worker exited unexpectedly; restarting (total restarts: %d).",
                    self.worker_restarts,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                self.worker_restarts += 1
                log.exception(
                    "Audit notification worker crashed; restarting (total restarts: %d).",
                    self.worker_restarts,
                )
            await asyncio.sleep(delay)

    async def run(self) -> None:
        while True:
            channel, embed = await self._queue.get()
            started_at = time.monotonic()
            enqueued_at = self._pending_enqueued_at.popleft() if self._pending_enqueued_at else started_at
            self._queue_wait_samples.append((started_at, max(0.0, started_at - enqueued_at) * 1000))
            self.in_flight = 1
            self.in_flight_started_at = started_at
            try:
                for attempt in range(1, self.max_delivery_attempts + 1):
                    try:
                        await asyncio.wait_for(
                            channel.send(
                                embed=embed,
                                allowed_mentions=discord.AllowedMentions.none(),
                            ),
                            timeout=max(0.1, float(self.delivery_timeout_seconds)),
                        )
                        self.delivered += 1
                        break
                    except asyncio.TimeoutError:
                        self._record_failure(channel, "timeout")
                        self.delivery_timeouts += 1
                        self.failed += 1
                        log.warning(
                            "Audit notification delivery timed out for channel %s after %.1fs; outcome is unknown and will not be retried.",
                            channel.id, self.delivery_timeout_seconds,
                        )
                        break
                    except discord.Forbidden:
                        self._record_failure(channel, "forbidden")
                        self.failed += 1
                        log.warning("Audit notification delivery was rejected for channel %s.", channel.id)
                        break
                    except discord.NotFound:
                        self._record_failure(channel, "not_found")
                        self.failed += 1
                        log.warning("Audit notification destination was not found for channel %s.", channel.id)
                        break
                    except discord.HTTPException as exc:
                        status = int(getattr(exc, "status", 0) or 0)
                        retryable = status == 429 or status >= 500
                        if not retryable or attempt >= self.max_delivery_attempts:
                            self._record_failure(
                                channel,
                                f"http_{status}_retry_exhausted" if retryable else f"http_{status or 'unknown'}",
                            )
                            self.failed += 1
                            if retryable and attempt >= self.max_delivery_attempts:
                                self.retry_exhausted += 1
                            log.warning(
                                "Audit notification delivery failed for channel %s (HTTP %s, attempt %d).",
                                channel.id, status or "unknown", attempt,
                            )
                            break
                        self.retry_attempts += 1
                        retry_after = getattr(exc, "retry_after", None) if status == 429 else None
                        delay = min(
                            self.retry_max_seconds,
                            max(0.0, float(retry_after)) if retry_after is not None
                            else self.retry_base_seconds * (2 ** (attempt - 1)),
                        )
                        log.warning(
                            "Transient audit notification failure for channel %s (HTTP %s); retrying in %.2fs.",
                            channel.id, status, delay,
                        )
                        await asyncio.sleep(delay)
                    except Exception:
                        self._record_failure(channel, "unexpected_error")
                        self.failed += 1
                        log.exception("Unexpected audit notification delivery failure for channel %s.", channel.id)
                        break
            finally:
                finished_at = time.monotonic()
                self._delivery_duration_samples.append(
                    (finished_at, max(0.0, finished_at - started_at) * 1000)
                )
                self.in_flight = 0
                self.in_flight_started_at = None
                self._queue.task_done()
            if self.min_interval:
                await asyncio.sleep(self.min_interval)



class DurableAuditNotificationWorker(AuditNotificationDispatcher):
    """PostgreSQL-backed outbox worker; leases permit safe multi-worker claiming."""

    def __init__(self, sessions, client: discord.Client, *, poll_interval: float = 1.0,
                 lease_seconds: int = 120, min_interval: float = 1.0) -> None:
        super().__init__(max_queue_size=500, min_interval=min_interval)
        self.sessions, self.client = sessions, client
        self.poll_interval = max(0.1, float(poll_interval))
        self.lease_seconds = max(30, int(lease_seconds))
        self._stop_requested = False
        self._stopped = asyncio.Event()
        self._active = asyncio.Event()
        self._active.set()
        self._durable_pending = 0

    @property
    def pending(self) -> int:
        return self._durable_pending

    async def _claim(self):
        now = datetime.now(timezone.utc)
        async with self.sessions() as session:
            async with session.begin():
                stale = await session.scalars(
                    select(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.status == "processing",
                        AuditNotificationOutbox.claimed_at < now - timedelta(seconds=self.lease_seconds),
                    ).order_by(
                        AuditNotificationOutbox.claimed_at,
                        AuditNotificationOutbox.id,
                    ).with_for_update(skip_locked=True).limit(100)
                )
                for item in stale:
                    active_attempt = await session.scalar(
                        select(AuditNotificationAttempt).where(
                            AuditNotificationAttempt.outbox_id == item.id,
                            AuditNotificationAttempt.finished_at.is_(None),
                        ).order_by(AuditNotificationAttempt.id.desc()).with_for_update().limit(1)
                    )
                    if active_attempt is not None:
                        active_attempt.outcome = "interrupted"
                        active_attempt.failure_category = "stale_lease_recovered"
                        active_attempt.finished_at = now
                    item.status, item.claimed_at = "pending", None
                    item.available_at = now
                    item.last_failure_category = "stale_lease_recovered"
                # Database.sessions disables autoflush, so persist the reclaimed
                # row and interrupted attempt before selecting the pending queue.
                await session.flush()
                row = await session.scalar(
                    select(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.status == "pending",
                        AuditNotificationOutbox.available_at <= now,
                    ).order_by(AuditNotificationOutbox.available_at, AuditNotificationOutbox.id)
                    .with_for_update(skip_locked=True).limit(1)
                )
                if row is None:
                    self._durable_pending = int(await session.scalar(
                        select(func.count()).select_from(AuditNotificationOutbox).where(
                            AuditNotificationOutbox.status == "pending"
                        )
                    ) or 0)
                    return None
                row.status, row.claimed_at = "processing", now
                row.attempts += 1
                session.add(AuditNotificationAttempt(
                    outbox_id=row.id, attempt_number=row.attempts, outcome="processing", started_at=now,
                ))
                self._durable_pending = int(await session.scalar(
                    select(func.count()).select_from(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.status == "pending"
                    )
                ) or 0)
                return int(row.id), int(row.channel_id), dict(row.payload), int(row.attempts)

    async def _finish(
        self, row_id: int, status: str, category: str | None = None,
        delay: float = 0.0, *, attempt_number: int,
    ) -> bool:
        """Finalize only the exact attempt that still owns the outbox row."""
        async with self.sessions() as session:
            async with session.begin():
                row = await session.scalar(
                    select(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.id == row_id,
                        AuditNotificationOutbox.status == "processing",
                        AuditNotificationOutbox.attempts == attempt_number,
                    ).with_for_update()
                )
                if row is None:
                    return False
                attempt = await session.scalar(
                    select(AuditNotificationAttempt).where(
                        AuditNotificationAttempt.outbox_id == row_id,
                        AuditNotificationAttempt.attempt_number == attempt_number,
                        AuditNotificationAttempt.finished_at.is_(None),
                    ).with_for_update()
                )
                if attempt is None:
                    return False
                row.status, row.claimed_at = status, None
                row.last_failure_category = category[:50] if category else None
                attempt.outcome = "delivered" if status == "delivered" else (
                    "retry_scheduled" if status == "pending" else "failed"
                )
                attempt.failure_category = category[:50] if category else None
                attempt.retry_delay_seconds = max(0.0, float(delay)) if status == "pending" else None
                attempt.finished_at = datetime.now(timezone.utc)
                if status == "delivered":
                    row.delivered_at = datetime.now(timezone.utc)
                elif status == "pending":
                    row.available_at = datetime.now(timezone.utc) + timedelta(seconds=max(0, delay))
                return True

    async def _fail(
        self, row_id: int, channel_id: int, category: str, *, attempt_number: int,
    ) -> bool:
        accepted = await self._finish(
            row_id, "failed", category, attempt_number=attempt_number,
        )
        if accepted:
            self._record_failure(_AuditDiagnosticChannel(channel_id), category)
            self.failed += 1
        return accepted

    async def _http_failure(self, row_id: int, channel_id: int, attempts: int,
                            exc: discord.HTTPException) -> None:
        status = int(getattr(exc, "status", 0) or 0)
        retryable = status == 429 or status >= 500
        if retryable and attempts < self.max_delivery_attempts:
            retry_after = getattr(exc, "retry_after", None) if status == 429 else None
            delay = min(self.retry_max_seconds, max(0.0, float(retry_after)) if retry_after is not None
                        else self.retry_base_seconds * (2 ** (attempts - 1)))
            accepted = await self._finish(
                row_id, "pending", f"http_{status}", delay,
                attempt_number=attempts,
            )
            if accepted:
                self.retry_attempts += 1
            return
        category = f"http_{status or 'unknown'}_retry_exhausted" if retryable else f"http_{status or 'unknown'}"
        accepted = await self._fail(
            row_id, channel_id, category, attempt_number=attempts,
        )
        if accepted and retryable:
            self.retry_exhausted += 1

    async def _deliver(self, row_id: int, channel_id: int, payload: dict[str, object], attempts: int) -> None:
        channel = self.client.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.client.fetch_channel(channel_id)
            except discord.Forbidden:
                await self._fail(row_id, channel_id, "forbidden", attempt_number=attempts); return
            except discord.NotFound:
                await self._fail(row_id, channel_id, "not_found", attempt_number=attempts); return
            except discord.HTTPException as exc:
                await self._http_failure(row_id, channel_id, attempts, exc); return
        if not hasattr(channel, "send"):
            await self._fail(row_id, channel_id, "invalid_channel", attempt_number=attempts); return
        try:
            embed = discord.Embed.from_dict(payload)
        except (TypeError, ValueError):
            await self._fail(row_id, channel_id, "invalid_payload", attempt_number=attempts); return
        try:
            await asyncio.wait_for(channel.send(
                embed=embed, allowed_mentions=discord.AllowedMentions.none()
            ), timeout=max(0.1, float(self.delivery_timeout_seconds)))
        except asyncio.TimeoutError:
            accepted = await self._finish(
                row_id, "failed", "timeout", attempt_number=attempts,
            )
            if accepted:
                self._record_failure(_AuditDiagnosticChannel(channel_id), "timeout")
                self.delivery_timeouts += 1
                self.failed += 1
            return
        except discord.Forbidden:
            await self._fail(row_id, channel_id, "forbidden", attempt_number=attempts); return
        except discord.NotFound:
            await self._fail(row_id, channel_id, "not_found", attempt_number=attempts); return
        except discord.HTTPException as exc:
            await self._http_failure(row_id, channel_id, attempts, exc); return
        except Exception:
            await self._fail(row_id, channel_id, "unknown_outcome", attempt_number=attempts)
            log.exception("Unexpected durable audit delivery failure for channel %s.", channel_id)
            return
        if await self._finish(row_id, "delivered", attempt_number=attempts):
            self.delivered += 1

    async def run(self) -> None:
        self._stopped.clear()
        try:
            while not self._stop_requested:
                claimed = await self._claim()
                if claimed is None:
                    await asyncio.sleep(self.poll_interval)
                    continue
                row_id, channel_id, payload, attempts = claimed
                self.in_flight, self.in_flight_started_at = 1, time.monotonic()
                self._active.clear()
                started = time.monotonic()
                try:
                    await self._deliver(row_id, channel_id, payload, attempts)
                finally:
                    ended = time.monotonic()
                    self._delivery_duration_samples.append((ended, (ended-started)*1000))
                    self.in_flight, self.in_flight_started_at = 0, None
                    self._active.set()
                if self.min_interval:
                    await asyncio.sleep(self.min_interval)
        finally:
            self._stopped.set()

    async def run_supervised(self, restart_delay: float = 1.0) -> None:
        while not self._stop_requested:
            try:
                await self.run()
                if self._stop_requested:
                    return
                self.worker_restarts += 1
                log.error("Durable audit worker exited unexpectedly; restarting.")
            except asyncio.CancelledError:
                raise
            except Exception:
                self.worker_restarts += 1
                log.exception("Durable audit worker crashed; restarting.")
            if not self._stop_requested:
                await asyncio.sleep(max(0.1, float(restart_delay)))

    async def drain(self, timeout: float = 5.0) -> None:
        self._stop_requested = True
        await asyncio.wait_for(self._stopped.wait(), timeout=max(0.0, float(timeout)))
        await self._active.wait()


class AuditOutboxRetentionWorker:
    """Periodically prune terminal outbox, expired audit history and security incidents."""

    def __init__(self, sessions, *, delivered_retention_days: int = 30,
                 failed_retention_days: int = 90, interval_seconds: int = 3600,
                 batch_size: int = 500, history_default_retention_days: int = 365,
                 security_incident_retention_days: int = 365) -> None:
        self.sessions = sessions
        self.delivered_retention_days = max(1, int(delivered_retention_days))
        self.failed_retention_days = max(self.delivered_retention_days, int(failed_retention_days))
        self.interval_seconds = max(60, int(interval_seconds))
        self.batch_size = max(1, min(5000, int(batch_size)))
        self.history_default_retention_days = max(30, min(3650, int(history_default_retention_days)))
        self.security_incident_retention_days = max(30, min(3650, int(security_incident_retention_days)))
        self.last_run_at: str | None = None
        self.last_deleted_delivered = 0
        self.last_deleted_failed = 0
        self.last_deleted_history = 0
        self.last_deleted_security_incidents = 0
        self.total_deleted_delivered = 0
        self.total_deleted_failed = 0
        self.total_deleted_history = 0
        self.total_deleted_security_incidents = 0
        self.last_error_at: str | None = None
        self._history_guild_cursor = 0
        self._stop_requested = False

    async def _prune_status(self, status: str, cutoff: datetime, timestamp_column) -> int:
        async with self.sessions() as session:
            async with session.begin():
                ids = list((await session.scalars(
                    select(AuditNotificationOutbox.id).where(
                        AuditNotificationOutbox.status == status,
                        timestamp_column.is_not(None),
                        timestamp_column < cutoff,
                        AuditNotificationOutbox.claimed_at.is_(None),
                    ).order_by(timestamp_column, AuditNotificationOutbox.id)
                    .with_for_update(skip_locked=True).limit(self.batch_size)
                )).all())
                if not ids:
                    return 0
                result = await session.execute(
                    delete(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.id.in_(ids),
                        AuditNotificationOutbox.status == status,
                        AuditNotificationOutbox.claimed_at.is_(None),
                    )
                )
                return max(0, int(result.rowcount or 0))

    async def _prune_history(self, now: datetime) -> int:
        """Prune a bounded, fair batch while preserving active notification delivery."""
        async with self.sessions() as session:
            guild_ids = list((await session.scalars(
                select(AuditLogEntry.guild_id).distinct()
                .where(AuditLogEntry.guild_id > self._history_guild_cursor)
                .order_by(AuditLogEntry.guild_id).limit(100)
            )).all())
        if not guild_ids:
            self._history_guild_cursor = 0
            async with self.sessions() as session:
                guild_ids = list((await session.scalars(
                    select(AuditLogEntry.guild_id).distinct()
                    .order_by(AuditLogEntry.guild_id).limit(100)
                )).all())
        deleted = 0
        for guild_id in guild_ids:
            self._history_guild_cursor = int(guild_id)
            async with self.sessions() as session:
                async with session.begin():
                    retention_days = await session.scalar(
                        select(GuildAuditSettings.audit_history_retention_days).where(
                            GuildAuditSettings.guild_id == guild_id
                        )
                    )
                    days = self.history_default_retention_days if retention_days is None else int(retention_days)
                    if days <= 0:
                        continue
                    cutoff = now - timedelta(days=days)
                    active_delivery = exists(select(AuditNotificationOutbox.id).where(
                        AuditNotificationOutbox.audit_log_entry_id == AuditLogEntry.id,
                        AuditNotificationOutbox.status.in_(("pending", "processing")),
                    ))
                    ids = list((await session.scalars(
                        select(AuditLogEntry.id).where(
                            AuditLogEntry.guild_id == guild_id,
                            AuditLogEntry.created_at < cutoff,
                            ~active_delivery,
                        ).order_by(AuditLogEntry.created_at, AuditLogEntry.id)
                        .with_for_update(skip_locked=True).limit(self.batch_size - deleted)
                    )).all())
                    if not ids:
                        continue
                    outbox_ids = select(AuditNotificationOutbox.id).where(
                        AuditNotificationOutbox.audit_log_entry_id.in_(ids)
                    )
                    await session.execute(delete(AuditNotificationAttempt).where(
                        AuditNotificationAttempt.outbox_id.in_(outbox_ids)
                    ))
                    await session.execute(delete(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.audit_log_entry_id.in_(ids)
                    ))
                    result = await session.execute(delete(AuditLogEntry).where(AuditLogEntry.id.in_(ids)))
                    deleted += max(0, int(result.rowcount or 0))
            if deleted >= self.batch_size:
                break
        return deleted

    async def _prune_security_incidents(self, now: datetime) -> int:
        """Delete one bounded batch of expired security incidents."""
        cutoff = now - timedelta(days=self.security_incident_retention_days)
        async with self.sessions() as session:
            async with session.begin():
                ids = list((await session.scalars(
                    select(SecurityIncident.id).where(
                        SecurityIncident.created_at < cutoff,
                    ).order_by(SecurityIncident.created_at, SecurityIncident.id)
                    .with_for_update(skip_locked=True).limit(self.batch_size)
                )).all())
                if not ids:
                    return 0
                result = await session.execute(
                    delete(SecurityIncident).where(SecurityIncident.id.in_(ids))
                )
                return max(0, int(result.rowcount or 0))

    async def cleanup_once(self) -> tuple[int, int]:
        """Delete expired terminal outbox rows, audit history and security incidents."""
        now = datetime.now(timezone.utc)
        delivered = await self._prune_status(
            "delivered", now - timedelta(days=self.delivered_retention_days),
            AuditNotificationOutbox.delivered_at,
        )
        failed = await self._prune_status(
            "failed", now - timedelta(days=self.failed_retention_days),
            AuditNotificationOutbox.created_at,
        )
        history = await self._prune_history(now)
        security_incidents = await self._prune_security_incidents(now)
        self.last_deleted_delivered, self.last_deleted_failed = delivered, failed
        self.last_deleted_history = history
        self.last_deleted_security_incidents = security_incidents
        self.total_deleted_delivered += delivered
        self.total_deleted_failed += failed
        self.total_deleted_history += history
        self.total_deleted_security_incidents += security_incidents
        self.last_run_at = now.isoformat(timespec="seconds")
        self.last_error_at = None
        log.info(
            "Audit retention completed: deleted %d delivered, %d failed outbox row(s), %d audit event(s), and %d security incident(s).",
            delivered, failed, history, security_incidents,
        )
        return delivered, failed

    async def run(self) -> None:
        while not self._stop_requested:
            try:
                await self.cleanup_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.last_error_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                log.exception("Audit retention pass failed; it will retry next interval.")
            try:
                await asyncio.wait_for(self._wait_for_stop(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                pass

    async def _wait_for_stop(self) -> None:
        while not self._stop_requested:
            await asyncio.sleep(1)

    def stop(self) -> None:
        self._stop_requested = True


class _AuditDiagnosticChannel:
    def __init__(self, channel_id: int) -> None:
        self.id = channel_id


AUDIT_POSTGRES_BIGINT_MAX = 9_223_372_036_854_775_807
AUDIT_POSTGRES_INTEGER_MAX = 2_147_483_647


def _audit_positive_integer(
    value: object, label: str, *, maximum: int = AUDIT_POSTGRES_BIGINT_MAX,
) -> int:
    """Validate a Discord/database identifier without accepting bool or coercion."""
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(
            f"{label} must be a positive integer no greater than {maximum}."
        )
    return value


def _audit_optional_positive_integer(value: object, label: str) -> int | None:
    if value is None:
        return None
    return _audit_positive_integer(value, label)


def _audit_bounded_integer(
    value: object, label: str, *, minimum: int, maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}.")
    return value


def _audit_validate_event_type(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 50:
        raise ValueError("Audit event type must contain 1–50 non-whitespace characters.")
    return value


def _audit_validate_details(value: object) -> dict[str, object]:
    if value is None:
        return {}
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("Audit details must be a dictionary with string keys.")
    return value


def _audit_validate_aware_datetime(value: object, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be a timezone-aware datetime.")
    return value


class AuditLogService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self, guild_id: int, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        resource_type: str | None = None, resource_id: int | None = None,
        details: dict[str, object] | None = None,
    ) -> AuditLogEntry:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        event_type = _audit_validate_event_type(event_type)
        actor_id = _audit_optional_positive_integer(actor_id, "Actor ID")
        target_id = _audit_optional_positive_integer(target_id, "Target ID")
        channel_id = _audit_optional_positive_integer(channel_id, "Channel ID")
        resource_id = _audit_optional_positive_integer(resource_id, "Resource ID")
        if resource_type is not None and (
            not isinstance(resource_type, str)
            or not resource_type.strip()
            or resource_type != resource_type.strip()
            or len(resource_type) > 50
        ):
            raise ValueError("Audit resource type must contain 1–50 non-whitespace characters.")
        details = _audit_validate_details(details)
        entry = AuditLogEntry(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=target_id, channel_id=channel_id,
            resource_type=resource_type, resource_id=resource_id, details=details or {},
        )
        self.session.add(entry)
        await self.session.commit()
        return entry

    async def set_log_channel(self, guild_id: int, channel_id: int, actor_id: int) -> GuildAuditSettings:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        channel_id = _audit_positive_integer(channel_id, "Channel ID")
        actor_id = _audit_positive_integer(actor_id, "Actor ID")
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, log_channel_id=channel_id, enabled=True, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.log_channel_id = channel_id
            settings.enabled = True
            settings.updated_by = actor_id
        await self.session.commit()
        return settings

    async def disable_notifications(self, guild_id: int, actor_id: int) -> None:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        actor_id = _audit_positive_integer(actor_id, "Actor ID")
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, enabled=False, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.enabled = False
            settings.updated_by = actor_id
        await self.session.commit()

    async def get_settings(self, guild_id: int) -> GuildAuditSettings | None:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        return await self.session.get(GuildAuditSettings, guild_id)

    @staticmethod
    def reliability_alert_reservation_diagnostics(
        settings: GuildAuditSettings | None, *, now: datetime | None = None,
    ) -> dict[str, object]:
        """Describe the persisted alert reservation without mutating or reclaiming it."""
        lease_seconds = 180
        claimed = settings.reliability_alert_claimed_at if settings is not None else None
        if settings is None or settings.reliability_alert_status != "sending" or claimed is None:
            return {"state": "not reserved", "age_seconds": None, "lease_seconds": lease_seconds}
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        if claimed.tzinfo is None:
            claimed = claimed.replace(tzinfo=timezone.utc)
        age_seconds = max(0, int((current - claimed).total_seconds()))
        state = "expired — reclaim eligible" if age_seconds >= lease_seconds else "active"
        return {"state": state, "age_seconds": age_seconds, "lease_seconds": lease_seconds}

    async def failed_notifications(self, guild_id: int, limit: int = 10) -> list[AuditNotificationOutbox]:
        """Return failed notification metadata without exposing serialized payloads."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        limit = _audit_bounded_integer(limit, "Failed notification limit", minimum=1, maximum=25)
        result = await self.session.scalars(
            select(AuditNotificationOutbox).where(
                AuditNotificationOutbox.guild_id == guild_id,
                AuditNotificationOutbox.status == "failed",
                AuditNotificationOutbox.claimed_at.is_(None),
            ).order_by(AuditNotificationOutbox.created_at.desc(), AuditNotificationOutbox.id.desc()).limit(limit)
        )
        return list(result.all())

    async def retry_failed_notification(self, guild_id: int, outbox_id: int, actor_id: int) -> dict[str, object] | None:
        """Requeue one failed row and append its operator audit event atomically."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        outbox_id = _audit_positive_integer(
            outbox_id, "Outbox ID", maximum=AUDIT_POSTGRES_INTEGER_MAX,
        )
        actor_id = _audit_positive_integer(actor_id, "Actor ID")
        row = await self.session.scalar(
            select(AuditNotificationOutbox).where(
                AuditNotificationOutbox.id == outbox_id,
                AuditNotificationOutbox.guild_id == guild_id,
                AuditNotificationOutbox.status == "failed",
                AuditNotificationOutbox.claimed_at.is_(None),
            ).with_for_update()
        )
        if row is None:
            return None
        previous_failure, previous_attempts = row.last_failure_category, int(row.attempts or 0)
        row.status, row.attempts = "pending", 0
        row.available_at = datetime.now(timezone.utc)
        row.claimed_at = row.delivered_at = None
        row.last_failure_category = "manual_retry"
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="audit_outbox_manual_retry",
            actor_id=actor_id, channel_id=row.channel_id,
            details={"outbox_id": outbox_id, "previous_failure": previous_failure,
                     "previous_attempts": previous_attempts},
        ))
        await self.session.commit()
        return {"outbox_id": outbox_id, "channel_id": int(row.channel_id),
                "previous_failure": previous_failure, "previous_attempts": previous_attempts}

    async def notification_diagnostics(self, guild_id: int, outbox_id: int) -> dict[str, object] | None:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        outbox_id = _audit_positive_integer(
            outbox_id, "Outbox ID", maximum=AUDIT_POSTGRES_INTEGER_MAX,
        )
        row = await self.session.scalar(select(AuditNotificationOutbox).where(
            AuditNotificationOutbox.id == outbox_id, AuditNotificationOutbox.guild_id == guild_id))
        if row is None:
            return None
        attempts = list((await self.session.scalars(
            select(AuditNotificationAttempt).where(AuditNotificationAttempt.outbox_id == outbox_id)
            .order_by(AuditNotificationAttempt.id.desc()).limit(20))).all())
        return {"outbox_id": int(row.id), "channel_id": int(row.channel_id), "status": row.status,
                "attempts": int(row.attempts or 0), "failure_category": row.last_failure_category,
                "created_at": row.created_at, "available_at": row.available_at,
                "delivered_at": row.delivered_at, "history": attempts}

    async def configure_history_retention(
        self, guild_id: int, actor_id: int, retention_days: int,
    ) -> GuildAuditSettings:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        actor_id = _audit_positive_integer(actor_id, "Actor ID")
        days = retention_days
        if type(days) is not int or (days != 0 and not 30 <= days <= 3650):
            raise ValueError("Audit history retention must be integer 0 (disabled) or between 30 and 3,650 days.")
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, enabled=False, updated_by=actor_id)
            self.session.add(settings)
        settings.audit_history_retention_days = days
        settings.updated_by = actor_id
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="audit_history_retention_configured",
            actor_id=actor_id,
            details={"retention_days": days, "enabled": days > 0},
        ))
        await self.session.commit()
        return settings

    async def configure_reliability_alerts(self, guild_id: int, actor_id: int, enabled: bool, cooldown_seconds: int = 900) -> GuildAuditSettings:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        actor_id = _audit_positive_integer(actor_id, "Actor ID")
        if type(enabled) is not bool:
            raise ValueError("Reliability alert enabled state must be a boolean.")
        cooldown_seconds = _audit_bounded_integer(
            cooldown_seconds, "Alert cooldown", minimum=60, maximum=86400,
        )
        if not 60 <= cooldown_seconds <= 86400:
            raise ValueError("Alert cooldown must be between 60 and 86400 seconds.")
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, enabled=False, updated_by=actor_id)
            self.session.add(settings)
        settings.reliability_alerts_enabled = enabled
        settings.reliability_alert_cooldown_seconds = cooldown_seconds
        settings.reliability_alert_fingerprint = None
        settings.reliability_alert_status = "idle"
        settings.reliability_alert_claimed_at = None
        settings.reliability_alert_sent_at = None
        settings.updated_by = actor_id
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="audit_reliability_alerts_configured",
            actor_id=actor_id,
            details={
                "enabled": enabled,
                "cooldown_seconds": cooldown_seconds,
            },
        ))
        await self.session.commit()
        return settings

    async def claim_reliability_alert(self, guild_id: int) -> dict[str, object] | None:
        """Atomically reserve a guild alert; row locking prevents concurrent replicas claiming it."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        settings = await self.session.scalar(select(GuildAuditSettings).where(
            GuildAuditSettings.guild_id == guild_id).with_for_update())
        if settings is None or not settings.reliability_alerts_enabled or not settings.enabled or settings.log_channel_id is None:
            return None
        stats = await self.notification_statistics(guild_id)
        fingerprint = "|".join(sorted(stats["alerts"]))
        if not fingerprint:
            settings.reliability_alert_fingerprint = None
            settings.reliability_alert_status = "idle"
            settings.reliability_alert_claimed_at = None
            await self.session.commit()
            return None
        now = datetime.now(timezone.utc)
        claimed = settings.reliability_alert_claimed_at
        if claimed is not None and claimed.tzinfo is None:
            claimed = claimed.replace(tzinfo=timezone.utc)
        if settings.reliability_alert_status == "sending" and claimed and (now - claimed).total_seconds() < 180:
            return None
        sent = settings.reliability_alert_sent_at
        if sent is not None and sent.tzinfo is None:
            sent = sent.replace(tzinfo=timezone.utc)
        changed = fingerprint != settings.reliability_alert_fingerprint
        elapsed = sent is None or (now - sent).total_seconds() >= settings.reliability_alert_cooldown_seconds
        if not changed and not elapsed:
            return None
        settings.reliability_alert_fingerprint = fingerprint
        settings.reliability_alert_status = "sending"
        settings.reliability_alert_claimed_at = now
        await self.session.commit()
        return {"channel_id": int(settings.log_channel_id), "alerts": list(stats["alerts"]), "stats": stats, "claimed_at": now}

    async def finish_reliability_alert(
        self, guild_id: int, *, delivered: bool, expected_claimed_at: datetime,
    ) -> None:
        """Finish only the reservation owned by this worker, fencing stale senders."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        if type(delivered) is not bool:
            raise ValueError("Reliability alert delivery state must be a boolean.")
        expected_claimed_at = _audit_validate_aware_datetime(
            expected_claimed_at, "Expected alert claim timestamp",
        )
        settings = await self.session.scalar(select(GuildAuditSettings).where(
            GuildAuditSettings.guild_id == guild_id).with_for_update())
        if settings is None or settings.reliability_alert_status != "sending":
            return
        current_claim = settings.reliability_alert_claimed_at
        expected_claim = expected_claimed_at
        if current_claim is not None and current_claim.tzinfo is None:
            current_claim = current_claim.replace(tzinfo=timezone.utc)
        if expected_claim.tzinfo is None:
            expected_claim = expected_claim.replace(tzinfo=timezone.utc)
        if current_claim != expected_claim:
            return
        settings.reliability_alert_status = "sent" if delivered else "idle"
        settings.reliability_alert_claimed_at = None
        if delivered:
            settings.reliability_alert_sent_at = datetime.now(timezone.utc)
        await self.session.commit()

    async def notification_statistics(self, guild_id: int) -> dict[str, object]:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        status_rows = await self.session.execute(
            select(AuditNotificationOutbox.status, func.count())
            .where(AuditNotificationOutbox.guild_id == guild_id).group_by(AuditNotificationOutbox.status))
        failure_rows = await self.session.execute(
            select(AuditNotificationOutbox.last_failure_category, func.count())
            .where(AuditNotificationOutbox.guild_id == guild_id,
                   AuditNotificationOutbox.status == "failed",
                   AuditNotificationOutbox.last_failure_category.is_not(None))
            .group_by(AuditNotificationOutbox.last_failure_category)
            .order_by(func.count().desc(), AuditNotificationOutbox.last_failure_category.asc()).limit(10))
        statuses = {str(k): int(v) for k, v in status_rows.all()}
        failures = {str(k): int(v) for k, v in failure_rows.all()}
        pending_age = await self.session.scalar(select(func.min(AuditNotificationOutbox.created_at)).where(
            AuditNotificationOutbox.guild_id == guild_id, AuditNotificationOutbox.status == "pending"))
        processing_age = await self.session.scalar(select(func.min(AuditNotificationOutbox.claimed_at)).where(
            AuditNotificationOutbox.guild_id == guild_id, AuditNotificationOutbox.status == "processing"))
        attempt_rows = await self.session.execute(
            select(AuditNotificationAttempt.outcome, func.count())
            .join(AuditNotificationOutbox, AuditNotificationOutbox.id == AuditNotificationAttempt.outbox_id)
            .where(AuditNotificationOutbox.guild_id == guild_id)
            .group_by(AuditNotificationAttempt.outcome))
        attempts = {str(k): int(v) for k, v in attempt_rows.all()}
        total, failed = sum(statuses.values()), statuses.get("failed", 0)
        now = datetime.now(timezone.utc)
        def age_seconds(value):
            if value is None: return None
            if value.tzinfo is None: value = value.replace(tzinfo=timezone.utc)
            return max(0, int((now - value).total_seconds()))
        pending_seconds, processing_seconds = age_seconds(pending_age), age_seconds(processing_age)
        alerts = []
        if failed: alerts.append("terminal_failures")
        if pending_seconds is not None and pending_seconds >= 60: alerts.append("pending_backlog")
        if processing_seconds is not None and processing_seconds >= 120: alerts.append("stalled_processing")
        rate = failed / total * 100.0 if total else 0.0
        if total >= 20 and rate >= 5.0: alerts.append("elevated_failure_rate")
        return {"statuses": statuses, "failures": failures, "attempts": attempts,
                "total": total, "failure_rate_percent": round(rate, 2),
                "pending_age_seconds": pending_seconds, "processing_age_seconds": processing_seconds,
                "alerts": alerts}

    async def recent(self, guild_id: int, limit: int = 15) -> list[AuditLogEntry]:
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        limit = _audit_bounded_integer(limit, "Audit history limit", minimum=1, maximum=50)
        result = await self.session.scalars(
            select(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id)
            .order_by(AuditLogEntry.created_at.desc(), AuditLogEntry.id.desc()).limit(limit)
        )
        return list(result.all())

    async def recent_for_case(
        self, guild_id: int, case_number: int, limit: int = 15,
    ) -> list[AuditLogEntry]:
        """Return only audit events relationally linked to one guild-scoped case."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        case_number = _audit_positive_integer(
            case_number, "Moderation case number", maximum=AUDIT_POSTGRES_INTEGER_MAX,
        )
        limit = _audit_bounded_integer(limit, "Case audit history limit", minimum=1, maximum=25)
        result = await self.session.scalars(
            select(AuditLogEntry)
            .join(ModerationCase, AuditLogEntry.moderation_case_id == ModerationCase.id)
            .where(
                AuditLogEntry.guild_id == guild_id,
                ModerationCase.guild_id == guild_id,
                ModerationCase.case_number == case_number,
            )
            .order_by(AuditLogEntry.created_at.desc(), AuditLogEntry.id.desc())
            .limit(limit)
        )
        return list(result.all())

    async def recent_for_resource(
        self, guild_id: int, resource_type: str, resource_id: int, limit: int = 15,
    ) -> list[AuditLogEntry]:
        """Return recent events linked to one guild-scoped Discord resource."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        if not isinstance(resource_type, str):
            raise ValueError("Resource type must be discord_channel or discord_role.")
        kind = resource_type.strip().lower()
        if kind not in {"discord_channel", "discord_role"}:
            raise ValueError("Resource type must be discord_channel or discord_role.")
        resource_id = _audit_positive_integer(resource_id, "Resource ID")
        limit = _audit_bounded_integer(limit, "Resource audit history limit", minimum=1, maximum=25)
        result = await self.session.scalars(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.resource_type == kind,
                AuditLogEntry.resource_id == int(resource_id),
            ).order_by(AuditLogEntry.created_at.desc(), AuditLogEntry.id.desc()).limit(limit)
        )
        return list(result.all())

    async def export_csv(
        self, guild_id: int, *, days: int = 30, limit: int = 1000,
    ) -> tuple[bytes, int, bool]:
        """Export bounded, metadata-only audit history for one guild as UTF-8 CSV."""
        guild_id = _audit_positive_integer(guild_id, "Guild ID")
        days = _audit_bounded_integer(days, "Audit export window", minimum=1, maximum=90)
        limit = _audit_bounded_integer(limit, "Audit export limit", minimum=1, maximum=1000)
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        result = await self.session.scalars(
            select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.created_at >= cutoff,
            ).order_by(AuditLogEntry.created_at.desc(), AuditLogEntry.id.desc()).limit(limit + 1)
        )
        rows = list(result.all())
        truncated = len(rows) > limit
        rows = rows[:limit]
        output = io.StringIO(newline="")
        fields = (
            "id", "guild_id", "event_type", "actor_id", "target_id",
            "channel_id", "moderation_case_id", "resource_type", "resource_id", "details", "created_at",
        )
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for entry in rows:
            details = json.dumps(
                entry.details or {}, sort_keys=True, separators=(",", ":"), default=str,
            )
            if len(details) > 4000:
                details = details[:3997] + "..."
            writer.writerow({
                "id": entry.id,
                "guild_id": entry.guild_id,
                "event_type": entry.event_type,
                "actor_id": entry.actor_id,
                "target_id": entry.target_id,
                "channel_id": entry.channel_id,
                "moderation_case_id": entry.moderation_case_id,
                "resource_type": entry.resource_type,
                "resource_id": entry.resource_id,
                "details": details,
                "created_at": entry.created_at.isoformat() if entry.created_at else "",
            })
        return output.getvalue().encode("utf-8"), len(rows), truncated

    async def emit(
        self, guild: discord.Guild, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        resource_type: str | None = None, resource_id: int | None = None,
        details: dict[str, object] | None = None,
        notification_dispatcher: AuditNotificationDispatcher | None = None,
    ) -> None:
        guild_id = _audit_positive_integer(getattr(guild, "id", None), "Guild ID")
        event_type = _audit_validate_event_type(event_type)
        actor_id = _audit_optional_positive_integer(actor_id, "Actor ID")
        target_id = _audit_optional_positive_integer(target_id, "Target ID")
        channel_id = _audit_optional_positive_integer(channel_id, "Channel ID")
        resource_id = _audit_optional_positive_integer(resource_id, "Resource ID")
        if resource_type is not None and (
            not isinstance(resource_type, str)
            or not resource_type.strip()
            or resource_type != resource_type.strip()
            or len(resource_type) > 50
        ):
            raise ValueError("Audit resource type must contain 1–50 non-whitespace characters.")
        details = _audit_validate_details(details)
        settings = await self.get_settings(guild_id)
        entry = AuditLogEntry(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=target_id, channel_id=channel_id,
            resource_type=resource_type, resource_id=resource_id, details=details or {},
        )
        self.session.add(entry)
        if settings is not None and settings.enabled and settings.log_channel_id is not None:
            description = "\n".join(
                "**" + key.replace("_", " ").title() + ":** " + str(value)
                for key, value in (details or {}).items()
            )[:4000] or "No additional metadata."
            embed = discord.Embed(title=event_type.replace("_", " ").title(),
                                  description=description, color=discord.Color.blurple())
            if actor_id is not None:
                embed.add_field(name="Actor", value=f"<@{actor_id}> ({actor_id})", inline=True)
            if target_id is not None:
                embed.add_field(name="Target", value=f"<@{target_id}> ({target_id})", inline=True)
            if channel_id is not None:
                embed.add_field(name="Channel", value=f"<#{channel_id}>", inline=True)
            await self.session.flush()
            self.session.add(AuditNotificationOutbox(
                audit_log_entry_id=entry.id, guild_id=guild_id,
                channel_id=settings.log_channel_id, payload=embed.to_dict(),
            ))
        await self.session.commit()
