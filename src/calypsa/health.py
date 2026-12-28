"""Read-only operational health snapshots for Calypsa."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import os
import threading
import time
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from calypsa.models import AuditNotificationOutbox, ScheduledJob, TemporaryDiscordRole


def process_memory_rss_mb(status_path: str = "/proc/self/status") -> int | str:
    """Return process resident memory in MiB when the OS exposes procfs."""
    try:
        for line in Path(status_path).read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                fields = line.split()
                if len(fields) >= 2 and fields[2].lower() == "kb":
                    return max(0, round(int(fields[1]) / 1024))
                return "n/a"
    except (OSError, ValueError, IndexError):
        return "n/a"
    return "n/a"


def process_cpu_time_seconds(stat_path: str = "/proc/self/stat") -> float | str:
    """Return cumulative user+system CPU time for this process when procfs is available."""
    try:
        stat = Path(stat_path).read_text(encoding="utf-8")
        # The command name is parenthesized and may itself contain spaces or parentheses.
        fields = stat[stat.rfind(")") + 2 :].split()
        ticks_per_second = int(os.sysconf("SC_CLK_TCK"))
        if len(fields) <= 12 or ticks_per_second <= 0:
            return "n/a"
        user_ticks = int(fields[11])
        system_ticks = int(fields[12])
        return round((user_ticks + system_ticks) / ticks_per_second, 2)
    except (OSError, ValueError, TypeError, IndexError, AttributeError):
        return "n/a"


def process_open_fd_count(fd_path: str = "/proc/self/fd") -> int | str:
    """Count process file descriptors when the host exposes Linux procfs."""
    try:
        return len(tuple(Path(fd_path).iterdir()))
    except OSError:
        return "n/a"


def container_memory_usage_percent(
    cgroup_root: str = "/sys/fs/cgroup",
    v1_root: str = "/sys/fs/cgroup/memory",
) -> float | str:
    """Return container memory-limit utilization from cgroup v2 or v1 when available."""
    roots = (
        (Path(cgroup_root) / "memory.max", Path(cgroup_root) / "memory.current"),
        (Path(v1_root) / "memory.limit_in_bytes", Path(v1_root) / "memory.usage_in_bytes"),
    )
    for limit_path, usage_path in roots:
        try:
            limit_text = limit_path.read_text(encoding="utf-8").strip()
            usage_text = usage_path.read_text(encoding="utf-8").strip()
            if limit_text == "max":
                continue
            limit = int(limit_text)
            usage = int(usage_text)
            if limit <= 0 or limit >= 1 << 60 or usage < 0:
                continue
            return round(min(100.0, max(0.0, usage / limit * 100)), 1)
        except (OSError, ValueError, TypeError):
            continue
    return "n/a"


def active_asyncio_task_count() -> int | str:
    """Return the number of unfinished tasks in the current event loop."""
    try:
        return len(asyncio.all_tasks())
    except RuntimeError:
        return "n/a"


async def monitor_event_loop_lag(bot: Any, interval_seconds: float = 5.0) -> None:
    """Continuously sample event-loop scheduling delay until the task is cancelled."""
    loop = asyncio.get_running_loop()
    interval = max(0.05, float(interval_seconds))
    deadline = loop.time() + interval
    while True:
        await asyncio.sleep(max(0.0, deadline - loop.time()))
        now = loop.time()
        lag_ms = max(0, round((now - deadline) * 1000))
        bot.event_loop_lag_ms = lag_ms
        samples = getattr(bot, "event_loop_lag_samples", None)
        if samples is None:
            samples = deque(maxlen=12)
            bot.event_loop_lag_samples = samples
        samples.append(lag_ms)
        bot.event_loop_lag_avg_ms = round(sum(samples) / len(samples), 2)
        bot.event_loop_lag_max_ms = max(samples)
        deadline += interval
        # Avoid a burst of immediate samples after a long event-loop stall.
        if deadline <= now:
            deadline = now + interval



def record_command_latency(bot: Any, duration_ms: float, command_name: str = "unknown") -> None:
    """Record one completed prefix or slash command duration, bounded in memory."""
    samples = getattr(bot, "command_latency_samples", None)
    if samples is None:
        samples = deque(maxlen=500)
        bot.command_latency_samples = samples
    safe_name = str(command_name or "unknown")[:80]
    samples.append((time.monotonic(), max(0.0, float(duration_ms)), safe_name))


def _recent_command_latency_samples(bot: Any) -> list[tuple[float, str]]:
    """Read both legacy two-field and current three-field samples safely."""
    now = time.monotonic()
    recent = []
    for sample in getattr(bot, "command_latency_samples", ()):
        if len(sample) < 2:
            continue
        timestamp, duration = sample[0], sample[1]
        name = sample[2] if len(sample) > 2 else "unknown"
        if now - timestamp <= 60.0:
            recent.append((max(0.0, float(duration)), str(name)))
    return recent


def command_latency_metrics(bot: Any) -> tuple[int, float | str, float | str]:
    """Return rolling 60-second command count, average and maximum duration."""
    recent = [duration for duration, _ in _recent_command_latency_samples(bot)]
    if not recent:
        return 0, "n/a", "n/a"
    return len(recent), round(sum(recent) / len(recent), 2), round(max(recent), 2)


def command_latency_breakdown(bot: Any, limit: int = 3) -> str:
    """Return the slowest command averages in the rolling 60-second window."""
    grouped: dict[str, list[float]] = {}
    for duration, name in _recent_command_latency_samples(bot):
        grouped.setdefault(name, []).append(duration)
    if not grouped:
        return "n/a"
    summaries = [
        (name, len(values), sum(values) / len(values), max(values))
        for name, values in grouped.items()
    ]
    summaries.sort(key=lambda item: (item[2], item[3]), reverse=True)
    return "; ".join(
        f"{name}: {count} runs, avg {average:.2f} ms, max {maximum:.2f} ms"
        for name, count, average, maximum in summaries[:max(1, min(limit, 5))]
    )

def record_command_outcome(bot: Any, succeeded: bool) -> None:
    """Record a framework-level command outcome in a bounded rolling sample."""
    samples = getattr(bot, "command_outcome_samples", None)
    if samples is None:
        samples = deque(maxlen=500)
        bot.command_outcome_samples = samples
    samples.append((time.monotonic(), bool(succeeded)))


def command_outcome_metrics(bot: Any) -> tuple[int, int, int, float | str]:
    """Return rolling 60-second totals for completed, successful and failed commands."""
    now = time.monotonic()
    samples = getattr(bot, "command_outcome_samples", ())
    recent = [success for timestamp, success in samples if now - timestamp <= 60.0]
    if not recent:
        return 0, 0, 0, "n/a"
    successes = sum(recent)
    failures = len(recent) - successes
    return len(recent), successes, failures, round(successes / len(recent) * 100, 2)


async def collect_health_snapshot(bot: Any) -> dict[str, int | str]:
    """Collect bounded, non-sensitive runtime diagnostics without exposing exceptions."""
    started_at = float(getattr(bot, "started_at", 0.0))
    uptime_seconds = max(0, int(time.monotonic() - started_at)) if started_at else 0
    latency_ms = round(float(getattr(bot, "latency", 0.0)) * 1000)
    guild_count = len(getattr(bot, "guilds", ()))

    command_count, command_avg_ms, command_max_ms = command_latency_metrics(bot)
    command_slowest = command_latency_breakdown(bot)
    outcome_count, command_successes, command_errors, command_success_rate = command_outcome_metrics(bot)

    database = getattr(bot, "database", None)
    database_latency_ms: int | str = "n/a"
    pool_checked_out: int | str = "n/a"
    pool_overflow: int | str = "n/a"
    pool_capacity: int | str = "n/a"
    pool_utilization: float | str = "n/a"
    if database is None:
        database_state = "not configured"
    else:
        try:
            check_started = time.perf_counter()
            await database.check_connection()
            database_latency_ms = max(0, round((time.perf_counter() - check_started) * 1000))
            database_state = "connected"
        except Exception:
            database_state = "unavailable"
        try:
            pool = database.engine.pool
            checked_out = getattr(pool, "checkedout", None)
            overflow = getattr(pool, "overflow", None)
            if callable(checked_out):
                pool_checked_out = max(0, int(checked_out()))
            if callable(overflow):
                pool_overflow = int(overflow())
            settings = getattr(bot, "settings", None)
            configured_size = getattr(settings, "db_pool_size", None)
            configured_overflow = getattr(settings, "db_max_overflow", None)
            if configured_size is not None and configured_overflow is not None:
                pool_capacity = max(1, int(configured_size) + int(configured_overflow))
                if isinstance(pool_checked_out, int):
                    pool_utilization = round(
                        min(100.0, max(0.0, pool_checked_out / pool_capacity * 100)), 1
                    )
        except Exception:
            # Pool telemetry is best-effort and must never break the status command.
            pool_checked_out = "unavailable"
            pool_overflow = "unavailable"

    audit_outbox_pending: int | str = "n/a"
    audit_outbox_processing: int | str = "n/a"
    audit_outbox_failed: int | str = "n/a"
    audit_outbox_oldest_age: int | str = "n/a"
    temporary_role_expiry_pending: int | str = "n/a"
    temporary_role_expiry_oldest_age: int | str = "n/a"
    scheduled_job_due_queued: int | str = "n/a"
    scheduled_job_oldest_due_age: int | str = "n/a"
    scheduled_job_pending_approval: int | str = "n/a"
    scheduled_job_pending_approval_oldest_age: int | str = "n/a"
    scheduled_job_expired_running: int | str = "n/a"
    scheduled_job_failed: int | str = "n/a"
    scheduled_job_delivery_unknown: int | str = "n/a"
    if database is not None:
        try:
            async with database.session() as session:
                audit_outbox_pending = int(await session.scalar(
                    select(func.count()).select_from(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.status == "pending"
                    )
                ) or 0)
                audit_outbox_processing = int(await session.scalar(
                    select(func.count()).select_from(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.status == "processing"
                    )
                ) or 0)
                audit_outbox_failed = int(await session.scalar(
                    select(func.count()).select_from(AuditNotificationOutbox).where(
                        AuditNotificationOutbox.status == "failed"
                    )
                ) or 0)
                oldest = await session.scalar(
                    select(func.min(AuditNotificationOutbox.created_at)).where(
                        AuditNotificationOutbox.status == "pending"
                    )
                )
                if oldest is None:
                    audit_outbox_oldest_age = 0
                else:
                    oldest_utc = oldest if oldest.tzinfo is not None else oldest.replace(tzinfo=timezone.utc)
                    audit_outbox_oldest_age = max(0, int(
                        (datetime.now(timezone.utc) - oldest_utc).total_seconds()
                    ))
                now_utc = datetime.now(timezone.utc)
                job_counts_result = await session.execute(
                    select(ScheduledJob.status, func.count(ScheduledJob.id))
                    .group_by(ScheduledJob.status)
                )
                job_counts = {
                    str(status): int(count) for status, count in job_counts_result.all()
                }
                scheduled_job_pending_approval = job_counts.get("pending_approval", 0)
                scheduled_job_failed = job_counts.get("failed", 0)
                scheduled_job_delivery_unknown = job_counts.get("delivery_unknown", 0)
                scheduled_job_due_queued = int(await session.scalar(
                    select(func.count()).select_from(ScheduledJob).where(
                        ScheduledJob.status == "queued",
                        ScheduledJob.run_at <= now_utc,
                    )
                ) or 0)
                scheduled_job_expired_running = int(await session.scalar(
                    select(func.count()).select_from(ScheduledJob).where(
                        ScheduledJob.status == "running",
                        ScheduledJob.lease_expires_at.is_not(None),
                        ScheduledJob.lease_expires_at <= now_utc,
                    )
                ) or 0)
                oldest_due_job = await session.scalar(
                    select(func.min(ScheduledJob.run_at)).where(
                        ScheduledJob.status == "queued",
                        ScheduledJob.run_at <= now_utc,
                    )
                )
                if oldest_due_job is None:
                    scheduled_job_oldest_due_age = 0
                else:
                    oldest_due_utc = (
                        oldest_due_job if oldest_due_job.tzinfo is not None
                        else oldest_due_job.replace(tzinfo=timezone.utc)
                    )
                    scheduled_job_oldest_due_age = max(0, int(
                        (now_utc - oldest_due_utc).total_seconds()
                    ))
                oldest_approval = await session.scalar(
                    select(func.min(ScheduledJob.created_at)).where(
                        ScheduledJob.status == "pending_approval"
                    )
                )
                if oldest_approval is None:
                    scheduled_job_pending_approval_oldest_age = 0
                else:
                    oldest_approval_utc = (
                        oldest_approval if oldest_approval.tzinfo is not None
                        else oldest_approval.replace(tzinfo=timezone.utc)
                    )
                    scheduled_job_pending_approval_oldest_age = max(0, int(
                        (now_utc - oldest_approval_utc).total_seconds()
                    ))
                temporary_role_expiry_pending = int(await session.scalar(
                    select(func.count()).select_from(TemporaryDiscordRole).where(
                        TemporaryDiscordRole.expires_at <= now_utc
                    )
                ) or 0)
                oldest_expiry = await session.scalar(
                    select(func.min(TemporaryDiscordRole.expires_at)).where(
                        TemporaryDiscordRole.expires_at <= now_utc
                    )
                )
                if oldest_expiry is None:
                    temporary_role_expiry_oldest_age = 0
                else:
                    oldest_expiry_utc = (
                        oldest_expiry if oldest_expiry.tzinfo is not None
                        else oldest_expiry.replace(tzinfo=timezone.utc)
                    )
                    temporary_role_expiry_oldest_age = max(0, int(
                        (now_utc - oldest_expiry_utc).total_seconds()
                    ))
        except Exception:
            # Status remains available while the database or a migration is unavailable.
            pass

    role_expiry_task = getattr(bot, "_role_expiry_task", None)
    temporary_role_expiry_worker = (
        "running" if role_expiry_task is not None and not role_expiry_task.done()
        else "stopped" if role_expiry_task is not None else "not configured"
    )

    audit_dispatcher = getattr(bot, "_audit_notification_dispatcher", None)
    audit_queue_pending = max(0, int(getattr(audit_dispatcher, "pending", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_capacity = max(1, int(getattr(audit_dispatcher, "capacity", 500))) if audit_dispatcher is not None else "n/a"
    audit_queue_enqueued = max(0, int(getattr(audit_dispatcher, "enqueued", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_peak_pending = max(0, int(getattr(audit_dispatcher, "peak_pending", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_utilization = round(audit_queue_pending / audit_queue_capacity * 100, 1) if isinstance(audit_queue_pending, int) and isinstance(audit_queue_capacity, int) else "n/a"
    audit_queue_delivered = max(0, int(getattr(audit_dispatcher, "delivered", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_failed = max(0, int(getattr(audit_dispatcher, "failed", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_dropped = max(0, int(getattr(audit_dispatcher, "dropped", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_retries = max(0, int(getattr(audit_dispatcher, "retry_attempts", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_retry_exhausted = max(0, int(getattr(audit_dispatcher, "retry_exhausted", 0))) if audit_dispatcher is not None else "n/a"
    audit_worker_restarts = max(0, int(getattr(audit_dispatcher, "worker_restarts", 0))) if audit_dispatcher is not None else "n/a"
    audit_delivery_timeouts = max(0, int(getattr(audit_dispatcher, "delivery_timeouts", 0))) if audit_dispatcher is not None else "n/a"
    audit_last_failure_category = getattr(audit_dispatcher, "last_failure_category", None) if audit_dispatcher is not None else None
    audit_last_failure_channel_id = getattr(audit_dispatcher, "last_failure_channel_id", None) if audit_dispatcher is not None else None
    audit_last_failure_at = getattr(audit_dispatcher, "last_failure_at", None) if audit_dispatcher is not None else None
    audit_shutdown_drain_timeouts = max(0, int(getattr(audit_dispatcher, "shutdown_drain_timeouts", 0))) if audit_dispatcher is not None else "n/a"
    audit_shutdown_abandoned_pending = max(0, int(getattr(audit_dispatcher, "shutdown_abandoned_pending", 0))) if audit_dispatcher is not None else "n/a"
    audit_shutdown_interrupted_in_flight = max(0, int(getattr(audit_dispatcher, "shutdown_interrupted_in_flight", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_oldest_age = max(0, int(getattr(audit_dispatcher, "oldest_pending_age_seconds", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_in_flight = max(0, int(getattr(audit_dispatcher, "in_flight", 0))) if audit_dispatcher is not None else "n/a"
    audit_queue_in_flight_age = max(0, int(getattr(audit_dispatcher, "in_flight_age_seconds", 0))) if audit_dispatcher is not None else "n/a"
    queue_wait_metrics = getattr(audit_dispatcher, "queue_wait_metrics", (0, "n/a", "n/a"))
    delivery_duration_metrics = getattr(audit_dispatcher, "delivery_duration_metrics", (0, "n/a", "n/a"))
    audit_queue_wait_count, audit_queue_wait_avg_ms, audit_queue_wait_max_ms = queue_wait_metrics
    audit_delivery_count, audit_delivery_avg_ms, audit_delivery_max_ms = delivery_duration_metrics
    retention_worker = getattr(bot, "_audit_outbox_retention_worker", None)
    retention_task = getattr(bot, "_audit_outbox_retention_task", None)
    audit_retention_state = ("running" if retention_task is not None and not retention_task.done()
                             else "stopped" if retention_task is not None else "not configured")
    audit_retention_last_run = getattr(retention_worker, "last_run_at", None) or "n/a"
    audit_retention_last_error = getattr(retention_worker, "last_error_at", None) or "n/a"
    audit_retention_interval_seconds = max(
        60, int(getattr(retention_worker, "interval_seconds", 3600))
    ) if retention_worker is not None else "n/a"
    audit_retention_last_run_age_seconds: int | str = "n/a"
    if audit_retention_last_run != "n/a":
        try:
            retention_last_run_dt = datetime.fromisoformat(str(audit_retention_last_run))
            if retention_last_run_dt.tzinfo is None:
                retention_last_run_dt = retention_last_run_dt.replace(tzinfo=timezone.utc)
            audit_retention_last_run_age_seconds = max(
                0, int((datetime.now(timezone.utc) - retention_last_run_dt).total_seconds())
            )
        except (TypeError, ValueError, OverflowError):
            audit_retention_last_run_age_seconds = "n/a"
    audit_retention_deleted_delivered = max(0, int(getattr(retention_worker, "total_deleted_delivered", 0)))
    audit_retention_deleted_failed = max(0, int(getattr(retention_worker, "total_deleted_failed", 0)))
    audit_retention_deleted_history = max(0, int(getattr(retention_worker, "total_deleted_history", 0)))
    audit_retention_deleted_security_incidents = max(
        0, int(getattr(retention_worker, "total_deleted_security_incidents", 0))
    )
    audit_worker_task = getattr(bot, "_audit_notification_task", None)
    audit_worker_state = ("running" if audit_worker_task is not None and not audit_worker_task.done()
                          else "stopped" if audit_worker_task is not None else "starting")

    worker_task = getattr(bot, "_scheduled_worker_task", None)
    if database is None:
        scheduler_state = "not configured"
    elif worker_task is not None and not worker_task.done():
        scheduler_state = "running"
    elif worker_task is not None and worker_task.done():
        scheduler_state = "stopped"
    else:
        scheduler_state = "starting"

    return {
        "latency_ms": latency_ms,
        "command_count_60s": command_count,
        "command_avg_ms_60s": command_avg_ms,
        "command_max_ms_60s": command_max_ms,
        "command_slowest_60s": command_slowest,
        "command_outcome_count_60s": outcome_count,
        "command_success_60s": command_successes,
        "command_error_60s": command_errors,
        "command_success_rate_60s": command_success_rate,
        "process_memory_mb": process_memory_rss_mb(),
        "container_memory_percent": container_memory_usage_percent(),
        "process_cpu_seconds": process_cpu_time_seconds(),
        "open_file_descriptors": process_open_fd_count(),
        "active_threads": threading.active_count(),
        "active_asyncio_tasks": active_asyncio_task_count(),
        "event_loop_lag_ms": getattr(bot, "event_loop_lag_ms", "n/a"),
        "event_loop_lag_avg_ms": getattr(bot, "event_loop_lag_avg_ms", "n/a"),
        "event_loop_lag_max_ms": getattr(bot, "event_loop_lag_max_ms", "n/a"),
        "gateway_disconnects": getattr(bot, "gateway_disconnects", 0),
        "gateway_resumes": getattr(bot, "gateway_resumes", 0),
        "guild_count": guild_count,
        "uptime_seconds": uptime_seconds,
        "database": database_state,
        "database_latency_ms": database_latency_ms,
        "pool_checked_out": pool_checked_out,
        "pool_overflow": pool_overflow,
        "pool_capacity": pool_capacity,
        "pool_utilization_percent": pool_utilization,
        "scheduler": scheduler_state,
        "audit_queue_pending": audit_queue_pending,
        "audit_queue_capacity": audit_queue_capacity,
        "audit_queue_utilization_percent": audit_queue_utilization,
        "audit_queue_peak_pending": audit_queue_peak_pending,
        "audit_queue_enqueued": audit_queue_enqueued,
        "audit_queue_delivered": audit_queue_delivered,
        "audit_queue_failed": audit_queue_failed,
        "audit_queue_dropped": audit_queue_dropped,
        "audit_queue_retries": audit_queue_retries,
        "audit_queue_retry_exhausted": audit_queue_retry_exhausted,
        "audit_worker_restarts": audit_worker_restarts,
        "audit_delivery_timeouts": audit_delivery_timeouts,
        "audit_last_failure_category": audit_last_failure_category or "n/a",
        "audit_last_failure_channel_id": audit_last_failure_channel_id if audit_last_failure_channel_id is not None else "n/a",
        "audit_last_failure_at": audit_last_failure_at or "n/a",
        "audit_shutdown_drain_timeouts": audit_shutdown_drain_timeouts,
        "audit_shutdown_abandoned_pending": audit_shutdown_abandoned_pending,
        "audit_shutdown_interrupted_in_flight": audit_shutdown_interrupted_in_flight,
        "audit_queue_in_flight": audit_queue_in_flight,
        "audit_queue_in_flight_age_seconds": audit_queue_in_flight_age,
        "audit_queue_wait_sample_count": audit_queue_wait_count,
        "audit_queue_wait_avg_ms": audit_queue_wait_avg_ms,
        "audit_queue_wait_max_ms": audit_queue_wait_max_ms,
        "audit_delivery_sample_count": audit_delivery_count,
        "audit_delivery_avg_ms": audit_delivery_avg_ms,
        "audit_delivery_max_ms": audit_delivery_max_ms,
        "audit_queue_oldest_age_seconds": audit_queue_oldest_age,
        "audit_worker": audit_worker_state,
        "audit_retention_worker": audit_retention_state,
        "audit_retention_last_run": audit_retention_last_run,
        "audit_retention_last_run_age_seconds": audit_retention_last_run_age_seconds,
        "audit_retention_interval_seconds": audit_retention_interval_seconds,
        "audit_retention_last_error": audit_retention_last_error,
        "audit_retention_deleted_delivered": audit_retention_deleted_delivered,
        "audit_retention_deleted_failed": audit_retention_deleted_failed,
        "audit_retention_deleted_history": audit_retention_deleted_history,
        "audit_retention_deleted_security_incidents": audit_retention_deleted_security_incidents,
        "audit_outbox_pending": audit_outbox_pending,
        "audit_outbox_processing": audit_outbox_processing,
        "audit_outbox_failed": audit_outbox_failed,
        "audit_outbox_oldest_age_seconds": audit_outbox_oldest_age,
        "scheduled_job_due_queued": scheduled_job_due_queued,
        "scheduled_job_oldest_due_age_seconds": scheduled_job_oldest_due_age,
        "scheduled_job_pending_approval": scheduled_job_pending_approval,
        "scheduled_job_pending_approval_oldest_age_seconds": scheduled_job_pending_approval_oldest_age,
        "scheduled_job_expired_running": scheduled_job_expired_running,
        "scheduled_job_failed": scheduled_job_failed,
        "scheduled_job_delivery_unknown": scheduled_job_delivery_unknown,
        "temporary_role_expiry_pending": temporary_role_expiry_pending,
        "temporary_role_expiry_oldest_age_seconds": temporary_role_expiry_oldest_age,
        "temporary_role_expiry_worker": temporary_role_expiry_worker,
    }


def format_uptime(total_seconds: int) -> str:
    """Render uptime as compact, human-readable units."""
    days, remainder = divmod(max(0, total_seconds), 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)



def health_warnings(snapshot: dict[str, int | str]) -> list[str]:
    """Return actionable health warnings using conservative runtime thresholds."""
    warnings: list[str] = []

    def number(key: str) -> float | None:
        value = snapshot.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    database = str(snapshot.get("database", "unavailable"))
    scheduler = str(snapshot.get("scheduler", "stopped"))
    if database != "connected":
        warnings.append(f"database is {database}")
    if scheduler not in {"running", "not configured"}:
        warnings.append(f"scheduler is {scheduler}")

    gateway = number("latency_ms")
    if gateway is not None and gateway > 1000:
        warnings.append(f"gateway latency is high ({gateway:.0f} ms)")

    current = number("event_loop_lag_ms")
    average = number("event_loop_lag_avg_ms")
    peak = number("event_loop_lag_max_ms")
    if ((current is not None and current > 250)
            or (average is not None and average > 250)
            or (peak is not None and peak > 1000)):
        value = peak if peak is not None else current
        warnings.append(f"event loop is delayed (60s peak {value:.0f} ms)" if value is not None else "event loop is delayed")

    db_latency = number("database_latency_ms")
    if db_latency is not None and db_latency > 1000:
        warnings.append(f"database response is slow ({db_latency:.0f} ms)")

    container_memory = number("container_memory_percent")
    if container_memory is not None and container_memory >= 90:
        warnings.append(f"container memory usage is high ({container_memory:.1f}%)")

    overflow = number("pool_overflow")
    if overflow is not None and overflow > 0:
        warnings.append(f"database pool overflow is in use ({overflow:.0f})")

    pool_utilization = number("pool_utilization_percent")
    if pool_utilization is not None and pool_utilization >= 90:
        warnings.append(f"database connection pool usage is high ({pool_utilization:.1f}%)")

    retention_worker = str(snapshot.get("audit_retention_worker", "unknown"))
    if retention_worker == "stopped":
        warnings.append("audit retention worker is stopped")
    elif retention_worker == "not configured" and database == "connected":
        warnings.append("audit retention worker is not configured")
    elif retention_worker == "running":
        last_run_age = number("audit_retention_last_run_age_seconds")
        retention_interval = number("audit_retention_interval_seconds")
        if (last_run_age is not None and retention_interval is not None
                and last_run_age > retention_interval * 2):
            warnings.append(
                f"audit retention worker has not completed a pass in {last_run_age:.0f} seconds"
            )
    retention_error = str(snapshot.get("audit_retention_last_error", "n/a"))
    if retention_error not in {"", "n/a", "None"}:
        warnings.append(f"audit retention worker last failed at {retention_error}")

    audit_pending = number("audit_queue_pending")
    audit_capacity = number("audit_queue_capacity")
    audit_utilization = number("audit_queue_utilization_percent")
    audit_dropped = number("audit_queue_dropped")
    audit_failed = number("audit_queue_failed")
    if audit_capacity is None or audit_capacity <= 0:
        audit_capacity = 500.0
    if audit_utilization is None and audit_pending is not None:
        audit_utilization = audit_pending / audit_capacity * 100
    if audit_pending is not None and audit_utilization is not None and audit_utilization >= 80:
        warnings.append(
            f"audit notification queue is nearing capacity "
            f"({audit_pending:.0f}/{audit_capacity:.0f} pending; {audit_utilization:.1f}%)"
        )
    if audit_failed is not None and audit_failed > 0:
        warnings.append(f"audit notification deliveries have failed ({audit_failed:.0f} total)")
    audit_worker_restarts = number("audit_worker_restarts")
    if audit_worker_restarts is not None and audit_worker_restarts > 0:
        warnings.append(f"audit notification worker restarted unexpectedly ({audit_worker_restarts:.0f} times)")
    audit_delivery_timeouts = number("audit_delivery_timeouts")
    if audit_delivery_timeouts is not None and audit_delivery_timeouts > 0:
        warnings.append(f"audit notification deliveries timed out ({audit_delivery_timeouts:.0f}; remote outcome unknown)")
    if audit_dropped is not None and audit_dropped > 0:
        warnings.append(f"audit notifications have been dropped ({audit_dropped:.0f} total)")
    outbox_pending = number("audit_outbox_pending")
    outbox_failed = number("audit_outbox_failed")
    outbox_age = number("audit_outbox_oldest_age_seconds")
    if outbox_pending is not None and outbox_pending > 0 and outbox_age is not None and outbox_age >= 60:
        warnings.append(f"durable audit outbox has pending work ({outbox_pending:.0f}; oldest {outbox_age:.0f}s)")
    if outbox_failed is not None and outbox_failed > 0:
        warnings.append(f"durable audit outbox has failed deliveries ({outbox_failed:.0f} total)")
    scheduled_due = number("scheduled_job_due_queued")
    scheduled_due_age = number("scheduled_job_oldest_due_age_seconds")
    if scheduled_due is not None and scheduled_due > 0 and scheduled_due_age is not None and scheduled_due_age >= 120:
        warnings.append(
            f"scheduled-job queue is overdue ({scheduled_due:.0f} due; oldest {scheduled_due_age:.0f}s)"
        )
    scheduled_expired = number("scheduled_job_expired_running")
    if scheduled_expired is not None and scheduled_expired > 0:
        warnings.append(f"scheduled jobs have expired worker leases ({scheduled_expired:.0f})")
    scheduled_unknown = number("scheduled_job_delivery_unknown")
    if scheduled_unknown is not None and scheduled_unknown > 0:
        warnings.append(
            f"scheduled message deliveries need operator review ({scheduled_unknown:.0f} outcome unknown)"
        )

    role_expiry_worker = str(snapshot.get("temporary_role_expiry_worker", "unknown"))
    if role_expiry_worker == "stopped":
        warnings.append("temporary-role expiry worker is stopped")
    role_expiry_pending = number("temporary_role_expiry_pending")
    role_expiry_age = number("temporary_role_expiry_oldest_age_seconds")
    if role_expiry_pending is not None and role_expiry_pending > 0 and role_expiry_age is not None and role_expiry_age >= 120:
        warnings.append(
            f"temporary-role expiry backlog is overdue ({role_expiry_pending:.0f} records; oldest {role_expiry_age:.0f}s)"
        )
    audit_age = number("audit_queue_oldest_age_seconds")
    audit_in_flight = number("audit_queue_in_flight")
    audit_in_flight_age = number("audit_queue_in_flight_age_seconds")
    audit_shutdown_abandoned = number("audit_shutdown_abandoned_pending")
    audit_shutdown_interrupted = number("audit_shutdown_interrupted_in_flight")
    audit_worker = str(snapshot.get("audit_worker", "unknown"))
    if audit_worker == "stopped":
        warnings.append("audit notification worker is stopped")
    if audit_pending is not None and audit_pending > 0 and audit_age is not None and audit_age >= 60:
        warnings.append(f"oldest audit notification has been pending for {audit_age:.0f}s")
    if audit_in_flight is not None and audit_in_flight > 0 and audit_in_flight_age is not None and audit_in_flight_age >= 60:
        warnings.append(f"audit notification delivery has been in flight for {audit_in_flight_age:.0f}s")
    if audit_shutdown_abandoned is not None and audit_shutdown_abandoned > 0:
        warnings.append(f"audit notifications were abandoned during shutdown ({audit_shutdown_abandoned:.0f} queued)")
    if audit_shutdown_interrupted is not None and audit_shutdown_interrupted > 0:
        warnings.append(f"audit notification delivery was interrupted during shutdown ({audit_shutdown_interrupted:.0f} in flight; outcome unknown)")

    count = number("command_outcome_count_60s")
    errors = number("command_error_60s")
    if count is not None and errors is not None and count >= 5:
        rate = errors / count * 100
        if rate >= 20:
            warnings.append(f"command error rate is elevated ({rate:.1f}%)")
    return warnings


def health_summary(snapshot: dict[str, int | str]) -> tuple[str, str]:
    """Return an overall state and a safe, concise diagnostic summary."""
    database = str(snapshot["database"])
    scheduler = str(snapshot["scheduler"])
    warnings = health_warnings(snapshot)
    state = "Degraded" if warnings else "Operational"
    details = (
        f"Gateway latency: {snapshot['latency_ms']} ms\n"
        f"Health warnings: {'; '.join(warnings) if warnings else 'none'}\n"
        f"Commands (60s): {snapshot.get('command_count_60s', 0)} · avg/max {snapshot.get('command_avg_ms_60s', 'n/a')} / {snapshot.get('command_max_ms_60s', 'n/a')} ms\n"
        f"Slowest commands (60s): {snapshot.get('command_slowest_60s', 'n/a')}\n"
        f"Command outcomes (60s): {snapshot.get('command_success_60s', 0)} success · {snapshot.get('command_error_60s', 0)} errors · {snapshot.get('command_success_rate_60s', 'n/a')}% success\n"
        f"Process memory: {snapshot.get('process_memory_mb', 'n/a')} MiB\n"
        f"Container memory limit: {snapshot.get('container_memory_percent', 'n/a')}%\n"
        f"Process CPU time: {snapshot.get('process_cpu_seconds', 'n/a')} s\n"
        f"Open file descriptors: {snapshot.get('open_file_descriptors', 'n/a')}\n"
        f"Active threads: {snapshot.get('active_threads', 'n/a')}\n"
        f"Active asyncio tasks: {snapshot.get('active_asyncio_tasks', 'n/a')}\n"
        f"Event loop lag: {snapshot.get('event_loop_lag_ms', 'n/a')} ms\n"
        f"Event loop lag (60s avg/max): {snapshot.get('event_loop_lag_avg_ms', 'n/a')} / {snapshot.get('event_loop_lag_max_ms', 'n/a')} ms\n"
        f"Gateway disconnects: {snapshot.get('gateway_disconnects', 0)}\n"
        f"Gateway resumes: {snapshot.get('gateway_resumes', 0)}\n"
        f"Servers: {snapshot['guild_count']}\n"
        f"Uptime: {format_uptime(int(snapshot['uptime_seconds']))}\n"
        f"Database: {database}\n"
        f"Database response: {snapshot.get('database_latency_ms', 'n/a')} ms\n"
        f"DB pool checked out: {snapshot.get('pool_checked_out', 'n/a')}\n"
        f"DB pool overflow: {snapshot.get('pool_overflow', 'n/a')}\n"
        f"DB pool capacity: {snapshot.get('pool_capacity', 'n/a')} "
        f"({snapshot.get('pool_utilization_percent', 'n/a')}%)\n"
        f"Temporary-role expiry: {snapshot.get('temporary_role_expiry_pending', 'n/a')} overdue · "
        f"oldest {snapshot.get('temporary_role_expiry_oldest_age_seconds', 'n/a')}s · "
        f"worker {snapshot.get('temporary_role_expiry_worker', 'n/a')}\n"
        f"Scheduler worker: {scheduler}\n"
        f"Scheduled jobs: {snapshot.get('scheduled_job_due_queued', 'n/a')} due queued · "
        f"oldest due {snapshot.get('scheduled_job_oldest_due_age_seconds', 'n/a')}s · "
        f"{snapshot.get('scheduled_job_pending_approval', 'n/a')} pending approval "
        f"(oldest {snapshot.get('scheduled_job_pending_approval_oldest_age_seconds', 'n/a')}s) · "
        f"{snapshot.get('scheduled_job_expired_running', 'n/a')} expired leases · "
        f"{snapshot.get('scheduled_job_failed', 'n/a')} failed · "
        f"{snapshot.get('scheduled_job_delivery_unknown', 'n/a')} delivery outcome unknown\n"
        f"Audit notifications: {snapshot.get('audit_queue_pending', 'n/a')} pending/"
        f"{snapshot.get('audit_queue_capacity', 500)} capacity "
        f"({snapshot.get('audit_queue_utilization_percent', 'n/a')}%; "
        f"peak {snapshot.get('audit_queue_peak_pending', 'n/a')}) · "
        f"{snapshot.get('audit_queue_enqueued', 'n/a')} enqueued · "
        f"{snapshot.get('audit_queue_delivered', 'n/a')} delivered · "
        f"{snapshot.get('audit_queue_failed', 'n/a')} failed · "
        f"{snapshot.get('audit_queue_dropped', 'n/a')} dropped · "
        f"{snapshot.get('audit_queue_retries', 'n/a')} retries · "
        f"{snapshot.get('audit_queue_retry_exhausted', 'n/a')} retry-exhausted · "
        f"{snapshot.get('audit_worker_restarts', 'n/a')} worker restarts · "
        f"{snapshot.get('audit_delivery_timeouts', 'n/a')} delivery timeouts · "
        f"last failure {snapshot.get('audit_last_failure_category', 'n/a')} "
        f"(channel {snapshot.get('audit_last_failure_channel_id', 'n/a')} at {snapshot.get('audit_last_failure_at', 'n/a')}) · "
        f"{snapshot.get('audit_queue_in_flight', 'n/a')} in-flight "
        f"({snapshot.get('audit_queue_in_flight_age_seconds', 'n/a')}s) · "
        f"queue wait avg/max {snapshot.get('audit_queue_wait_avg_ms', 'n/a')}/{snapshot.get('audit_queue_wait_max_ms', 'n/a')} ms · "
        f"delivery avg/max {snapshot.get('audit_delivery_avg_ms', 'n/a')}/{snapshot.get('audit_delivery_max_ms', 'n/a')} ms · "
        f"shutdown timeouts {snapshot.get('audit_shutdown_drain_timeouts', 'n/a')} "
        f"(abandoned {snapshot.get('audit_shutdown_abandoned_pending', 'n/a')}, "
        f"interrupted {snapshot.get('audit_shutdown_interrupted_in_flight', 'n/a')}) · "
        f"oldest {snapshot.get('audit_queue_oldest_age_seconds', 'n/a')}s · "
        f"worker {snapshot.get('audit_worker', 'n/a')} · durable outbox "
        f"{snapshot.get('audit_outbox_pending', 'n/a')} pending / "
        f"{snapshot.get('audit_outbox_processing', 'n/a')} processing / "
        f"{snapshot.get('audit_outbox_failed', 'n/a')} failed · retention "
        f"{snapshot.get('audit_retention_worker', 'n/a')} · pruned "
        f"{snapshot.get('audit_retention_deleted_delivered', 'n/a')} delivered / "
        f"{snapshot.get('audit_retention_deleted_failed', 'n/a')} failed / "
        f"{snapshot.get('audit_retention_deleted_history', 'n/a')} history events / "
        f"{snapshot.get('audit_retention_deleted_security_incidents', 'n/a')} security incidents · last run "
        f"{snapshot.get('audit_retention_last_run', 'n/a')} "
        f"({snapshot.get('audit_retention_last_run_age_seconds', 'n/a')}s ago; "
        f"interval {snapshot.get('audit_retention_interval_seconds', 'n/a')}s) · last error "
        f"{snapshot.get('audit_retention_last_error', 'n/a')} · oldest "
        f"{snapshot.get('audit_outbox_oldest_age_seconds', 'n/a')}s)"
    )
    return state, details



class HealthAlertTracker:
    """Track health transitions and suppress repeated degraded notifications."""

    def __init__(self, cooldown_seconds: float = 900.0) -> None:
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.last_notified_state = "Operational"
        self.last_notified_at = 0.0

    def should_notify(self, state: str, now: float | None = None) -> bool:
        current = str(state)
        if current not in {"Operational", "Degraded"}:
            return False
        # Recovery is important and should not be delayed by the degraded-alert cooldown.
        if current == "Operational":
            return self.last_notified_state == "Degraded"
        if self.last_notified_at == 0.0 or self.last_notified_state != "Degraded":
            return True
        timestamp = time.monotonic() if now is None else float(now)
        return timestamp - self.last_notified_at >= self.cooldown_seconds

    def mark_notified(self, state: str, now: float | None = None) -> None:
        self.last_notified_state = str(state)
        self.last_notified_at = time.monotonic() if now is None else float(now)
