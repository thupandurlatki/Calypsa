from types import SimpleNamespace

import pytest

from calypsa.health import (
    collect_health_snapshot,
    container_memory_usage_percent,
    format_uptime,
    health_summary,
    health_warnings,
    process_cpu_time_seconds,
    process_memory_rss_mb,
    process_open_fd_count,
    monitor_event_loop_lag,
    record_command_latency,
    command_latency_metrics,
)


def test_format_uptime_uses_compact_units():
    assert format_uptime(0) == "0s"
    assert format_uptime(65) == "1m 5s"
    assert format_uptime(90061) == "1d 1h 1m 1s"


def test_health_summary_reports_degraded_database_without_exposing_errors():
    state, details = health_summary({
        "latency_ms": 42, "guild_count": 3, "uptime_seconds": 65,
        "database": "unavailable", "pool_checked_out": 1,
        "pool_overflow": 0, "scheduler": "stopped",
    })
    assert state == "Degraded"
    assert "Gateway latency: 42 ms" in details
    assert "Database: unavailable" in details
    assert "DB pool checked out: 1" in details
    assert "Active threads:" in details
    assert "Traceback" not in details


def test_health_summary_reports_operational_when_required_services_are_healthy():
    state, details = health_summary({
        "latency_ms": 18, "guild_count": 1, "uptime_seconds": 12,
        "database": "connected", "pool_checked_out": 2,
        "pool_overflow": 0, "scheduler": "running",
    })
    assert state == "Operational"
    assert "Scheduler worker: running" in details
    assert "DB pool overflow: 0" in details


@pytest.mark.asyncio
async def test_collect_health_snapshot_includes_pool_telemetry():
    class Pool:
        def checkedout(self):
            return 3

        def overflow(self):
            return 1

    class Database:
        engine = SimpleNamespace(pool=Pool())

        async def check_connection(self):
            return None

    bot = SimpleNamespace(
        started_at=0, latency=0.025, guilds=[1, 2], database=Database(),
        _scheduled_worker_task=None, gateway_disconnects=2, gateway_resumes=1,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["database"] == "connected"
    assert snapshot["pool_checked_out"] == 3
    assert snapshot["pool_overflow"] == 1
    assert isinstance(snapshot["active_threads"], int)
    assert snapshot["active_threads"] >= 1
    assert isinstance(snapshot["active_asyncio_tasks"], int)
    assert snapshot["active_asyncio_tasks"] >= 1
    assert snapshot["gateway_disconnects"] == 2
    assert snapshot["gateway_resumes"] == 1
    assert snapshot["scheduler"] == "starting"


@pytest.mark.asyncio
async def test_pool_telemetry_failure_does_not_break_status():
    class BrokenPool:
        def checkedout(self):
            raise RuntimeError("internal details")

        def overflow(self):
            return 0

    class Database:
        engine = SimpleNamespace(pool=BrokenPool())

        async def check_connection(self):
            return None

    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=Database(),
        _scheduled_worker_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["database"] == "connected"
    assert snapshot["pool_checked_out"] == "unavailable"


@pytest.mark.asyncio
async def test_collect_health_snapshot_measures_database_response_time():
    class Database:
        engine = SimpleNamespace(pool=SimpleNamespace(checkedout=lambda: 0, overflow=lambda: 0))

        async def check_connection(self):
            return None

    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=Database(),
        _scheduled_worker_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["database"] == "connected"
    assert isinstance(snapshot["database_latency_ms"], int)
    assert snapshot["database_latency_ms"] >= 0
    _, details = health_summary(snapshot)
    assert "Database response:" in details



def test_process_memory_rss_reads_linux_proc_status(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(Path, "read_text", lambda self, **kwargs: "Name:\tpython\nVmRSS:\t12345 kB\n")
    assert process_memory_rss_mb() == 12


def test_process_memory_rss_is_best_effort_when_procfs_is_unavailable(monkeypatch):
    from pathlib import Path

    def unavailable(self, **kwargs):
        raise OSError("private system detail")

    monkeypatch.setattr(Path, "read_text", unavailable)
    assert process_memory_rss_mb() == "n/a"



def test_process_cpu_time_parses_proc_stat(monkeypatch):
    from pathlib import Path

    # Fields after the closing command-name parenthesis: state, ..., utime, stime.
    fields = ["S"] + ["0"] * 10 + ["250", "150"]
    monkeypatch.setattr(Path, "read_text", lambda self, **kwargs: "123 (calypsa worker) " + " ".join(fields))
    monkeypatch.setattr("calypsa.health.os.sysconf", lambda key: 100)
    assert process_cpu_time_seconds() == 4.0


def test_process_cpu_time_is_best_effort_without_procfs(monkeypatch):
    from pathlib import Path

    def unavailable(self, **kwargs):
        raise OSError("private system detail")

    monkeypatch.setattr(Path, "read_text", unavailable)
    assert process_cpu_time_seconds() == "n/a"



def test_process_open_fd_count_reads_procfs(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(Path, "iterdir", lambda self: iter([Path("0"), Path("1"), Path("2")]))
    assert process_open_fd_count() == 3


def test_process_open_fd_count_is_best_effort_without_procfs(monkeypatch):
    from pathlib import Path

    def unavailable(self):
        raise OSError("private system detail")

    monkeypatch.setattr(Path, "iterdir", unavailable)
    assert process_open_fd_count() == "n/a"


@pytest.mark.asyncio
async def test_event_loop_lag_monitor_records_non_negative_delay_and_cancels_cleanly():
    import asyncio

    bot = SimpleNamespace(event_loop_lag_ms="n/a")
    task = asyncio.create_task(monitor_event_loop_lag(bot, interval_seconds=0.05))
    try:
        await asyncio.sleep(0.12)
        assert isinstance(bot.event_loop_lag_ms, int)
        assert bot.event_loop_lag_ms >= 0
        assert len(bot.event_loop_lag_samples) >= 1
        assert isinstance(bot.event_loop_lag_avg_ms, float)
        assert bot.event_loop_lag_max_ms >= bot.event_loop_lag_ms
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_health_snapshot_includes_event_loop_lag():
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, event_loop_lag_ms=7,
        event_loop_lag_avg_ms=5.5, event_loop_lag_max_ms=12,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["event_loop_lag_ms"] == 7
    assert snapshot["event_loop_lag_avg_ms"] == 5.5
    assert snapshot["event_loop_lag_max_ms"] == 12
    _, details = health_summary(snapshot)
    assert "Event loop lag: 7 ms" in details
    assert "Event loop lag (60s avg/max): 5.5 / 12 ms" in details


@pytest.mark.asyncio
async def test_health_summary_includes_gateway_reconnect_counters():
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, gateway_disconnects=4, gateway_resumes=3,
    )
    snapshot = await collect_health_snapshot(bot)
    _, details = health_summary(snapshot)
    assert "Gateway disconnects: 4" in details
    assert "Gateway resumes: 3" in details

def test_command_latency_metrics_use_rolling_window_and_bounded_samples(monkeypatch):
    import time
    from collections import deque

    now = time.monotonic()
    monkeypatch.setattr("calypsa.health.time.monotonic", lambda: now)
    bot = SimpleNamespace(command_latency_samples=deque([
        (now - 10, 100.0), (now - 30, 300.0), (now - 61, 900.0),
    ], maxlen=500))
    assert command_latency_metrics(bot) == (2, 200.0, 300.0)
    record_command_latency(bot, 50)
    count, average, maximum = command_latency_metrics(bot)
    assert count == 3
    assert average == 150.0
    assert maximum == 300.0


@pytest.mark.asyncio
async def test_health_snapshot_and_summary_include_command_latency():
    from collections import deque
    import time

    now = time.monotonic()
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        command_latency_samples=deque([(now - 2, 40.0), (now - 1, 80.0)], maxlen=500),
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["command_count_60s"] == 2
    assert snapshot["command_avg_ms_60s"] == 60.0
    assert snapshot["command_max_ms_60s"] == 80.0
    _, details = health_summary(snapshot)
    assert "Commands (60s): 2 · avg/max 60.0 / 80.0 ms" in details



def test_command_outcome_metrics_count_success_and_errors_in_rolling_window(monkeypatch):
    import time
    from collections import deque
    from calypsa.health import command_outcome_metrics, record_command_outcome

    now = time.monotonic()
    monkeypatch.setattr("calypsa.health.time.monotonic", lambda: now)
    bot = SimpleNamespace(command_outcome_samples=deque([
        (now - 10, True), (now - 20, False), (now - 61, False),
    ], maxlen=500))
    assert command_outcome_metrics(bot) == (2, 1, 1, 50.0)
    record_command_outcome(bot, True)
    assert command_outcome_metrics(bot) == (3, 2, 1, 66.67)


@pytest.mark.asyncio
async def test_health_snapshot_and_summary_include_command_outcomes():
    from collections import deque
    import time

    now = time.monotonic()
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        command_outcome_samples=deque([
            (now - 2, True), (now - 1, True), (now - 0.5, False),
        ], maxlen=500),
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["command_outcome_count_60s"] == 3
    assert snapshot["command_success_60s"] == 2
    assert snapshot["command_error_60s"] == 1
    assert snapshot["command_success_rate_60s"] == 66.67
    _, details = health_summary(snapshot)
    assert "Command outcomes (60s): 2 success · 1 errors · 66.67% success" in details



def test_command_latency_breakdown_groups_commands_and_sorts_slowest(monkeypatch):
    import time
    from collections import deque
    from calypsa.health import command_latency_breakdown

    now = time.monotonic()
    monkeypatch.setattr("calypsa.health.time.monotonic", lambda: now)
    bot = SimpleNamespace(command_latency_samples=deque([
        (now - 1, 20.0, "ping"),
        (now - 2, 100.0, "status"),
        (now - 3, 80.0, "status"),
        (now - 4, 5.0, "help"),
        (now - 61, 900.0, "old-command"),
    ], maxlen=500))
    result = command_latency_breakdown(bot)
    assert result.startswith("status: 2 runs, avg 90.00 ms, max 100.00 ms")
    assert "ping: 1 runs, avg 20.00 ms" in result
    assert "old-command" not in result


@pytest.mark.asyncio
async def test_health_snapshot_and_summary_include_slowest_commands():
    from collections import deque
    import time

    now = time.monotonic()
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        command_latency_samples=deque([
            (now - 2, 40.0, "ping"), (now - 1, 80.0, "status"),
        ], maxlen=500),
    )
    snapshot = await collect_health_snapshot(bot)
    assert "status: 1 runs, avg 80.00 ms" in snapshot["command_slowest_60s"]
    _, details = health_summary(snapshot)
    assert "Slowest commands (60s):" in details


def test_health_summary_degrades_on_severe_runtime_signals():
    from calypsa.health import health_warnings

    snapshot = {
        "latency_ms": 1400, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "pool_checked_out": 2, "pool_overflow": 1,
        "database_latency_ms": 1200, "scheduler": "running",
        "event_loop_lag_ms": 300, "event_loop_lag_avg_ms": 280,
        "event_loop_lag_max_ms": 1250,
        "command_outcome_count_60s": 10, "command_error_60s": 3,
    }
    warnings = health_warnings(snapshot)
    assert any("gateway latency" in warning for warning in warnings)
    assert any("event loop" in warning for warning in warnings)
    assert any("database response" in warning for warning in warnings)
    assert any("pool overflow" in warning for warning in warnings)
    assert any("command error rate" in warning for warning in warnings)
    state, details = health_summary(snapshot)
    assert state == "Degraded"
    assert "Health warnings:" in details


def test_health_summary_does_not_degrade_for_sparse_command_errors_or_missing_metrics():
    from calypsa.health import health_warnings

    snapshot = {
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "scheduler": "running",
        "command_outcome_count_60s": 2, "command_error_60s": 1,
    }
    assert health_warnings(snapshot) == []
    state, details = health_summary(snapshot)
    assert state == "Operational"
    assert "Health warnings: none" in details


def test_health_warnings_ignore_non_numeric_optional_values():
    from calypsa.health import health_warnings

    snapshot = {
        "database": "connected", "scheduler": "running",
        "latency_ms": "n/a", "event_loop_lag_ms": "n/a",
        "event_loop_lag_avg_ms": "n/a", "event_loop_lag_max_ms": "n/a",
        "database_latency_ms": "n/a", "pool_overflow": "unavailable",
        "command_outcome_count_60s": "n/a", "command_error_60s": "n/a",
    }
    assert health_warnings(snapshot) == []


def test_health_alert_tracker_notifies_transitions_and_suppresses_repeats():
    from calypsa.health import HealthAlertTracker

    tracker = HealthAlertTracker(cooldown_seconds=900)
    assert not tracker.should_notify("Operational", now=1000)
    assert tracker.should_notify("Degraded", now=1000)
    tracker.mark_notified("Degraded", now=1000)
    assert not tracker.should_notify("Degraded", now=1500)
    assert tracker.should_notify("Operational", now=1001)
    tracker.mark_notified("Operational", now=1001)
    assert not tracker.should_notify("Operational", now=5000)


def test_health_alert_tracker_retries_degraded_after_cooldown():
    from calypsa.health import HealthAlertTracker

    tracker = HealthAlertTracker(cooldown_seconds=900)
    assert tracker.should_notify("Degraded", now=10)
    tracker.mark_notified("Degraded", now=10)
    assert not tracker.should_notify("Degraded", now=909)
    assert tracker.should_notify("Degraded", now=910)


def test_health_summary_includes_audit_queue_counters():
    snapshot = {
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "pool_checked_out": 0,
        "pool_overflow": 0, "scheduler": "running",
        "audit_queue_pending": 12, "audit_queue_delivered": 100,
        "audit_queue_failed": 2, "audit_queue_dropped": 1,
    }
    state, details = health_summary(snapshot)
    assert state == "Degraded"
    assert "12 pending" in details
    assert "100 delivered" in details
    assert "2 failed" in details
    assert "1 dropped" in details
    warnings = health_warnings(snapshot)
    assert any("notification deliveries have failed (2 total)" in warning for warning in warnings)
    assert any("notifications have been dropped" in warning for warning in warnings)


def test_audit_delivery_failures_degrade_health_without_queue_drops():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_queue_pending": 0, "audit_queue_failed": 1,
        "audit_queue_dropped": 0,
    }
    warnings = health_warnings(snapshot)
    assert warnings == ["audit notification deliveries have failed (1 total)"]
    state, _ = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "scheduler": "running",
        **snapshot,
    })
    assert state == "Degraded"


def test_audit_delivery_timeouts_degrade_health_and_are_visible():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_delivery_timeouts": 2,
    }
    assert health_warnings(snapshot) == [
        "audit notification deliveries timed out (2; remote outcome unknown)"
    ]
    state, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        **snapshot,
    })
    assert state == "Degraded"
    assert "2 delivery timeouts" in details


def test_audit_worker_restarts_degrade_health_and_are_visible():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_worker_restarts": 2,
    }
    assert health_warnings(snapshot) == [
        "audit notification worker restarted unexpectedly (2 times)"
    ]
    state, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        **snapshot,
    })
    assert state == "Degraded"
    assert "2 worker restarts" in details


def test_zero_or_legacy_audit_failure_metrics_do_not_add_warnings():
    from calypsa.health import health_warnings

    base = {"database": "connected", "scheduler": "running", "audit_queue_failed": 0}
    assert health_warnings(base) == []
    assert health_warnings({"database": "connected", "scheduler": "running"}) == []


def test_audit_queue_backlog_degrades_health_at_capacity_warning_threshold():
    snapshot = {
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "pool_checked_out": 0,
        "pool_overflow": 0, "scheduler": "running",
        "audit_queue_pending": 400, "audit_queue_delivered": 0,
        "audit_queue_failed": 0, "audit_queue_dropped": 0,
    }
    assert any("nearing capacity" in warning for warning in health_warnings(snapshot))


@pytest.mark.asyncio
async def test_collect_health_snapshot_includes_audit_dispatcher_metrics():
    dispatcher = SimpleNamespace(pending=7, delivered=25, failed=3, dropped=2)
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        _audit_notification_dispatcher=dispatcher,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_queue_pending"] == 7
    assert snapshot["audit_queue_delivered"] == 25
    assert snapshot["audit_queue_failed"] == 3
    assert snapshot["audit_queue_dropped"] == 2


@pytest.mark.asyncio
async def test_health_snapshot_reports_audit_worker_and_queue_age():
    dispatcher = SimpleNamespace(
        pending=2, delivered=8, failed=1, dropped=0,
        oldest_pending_age_seconds=75,
    )
    worker = SimpleNamespace(done=lambda: False)
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        _audit_notification_dispatcher=dispatcher,
        _audit_notification_task=worker,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_queue_oldest_age_seconds"] == 75
    assert snapshot["audit_worker"] == "running"
    warnings = health_warnings(snapshot)
    assert any("pending for 75s" in warning for warning in warnings)


def test_health_degrades_when_audit_worker_is_stopped():
    warnings = health_warnings({
        "database": "connected", "scheduler": "running",
        "audit_queue_pending": 0, "audit_queue_dropped": 0,
        "audit_queue_oldest_age_seconds": 0, "audit_worker": "stopped",
    })
    assert "audit notification worker is stopped" in warnings



def test_health_summary_includes_audit_retry_telemetry():
    snapshot = {
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "pool_checked_out": 0,
        "pool_overflow": 0, "scheduler": "running",
        "audit_queue_pending": 0, "audit_queue_delivered": 8,
        "audit_queue_failed": 1, "audit_queue_dropped": 0,
        "audit_queue_retries": 4, "audit_queue_retry_exhausted": 1,
    }
    _, details = health_summary(snapshot)
    assert "4 retries" in details
    assert "1 retry-exhausted" in details


@pytest.mark.asyncio
async def test_collect_health_snapshot_includes_audit_retry_metrics():
    dispatcher = SimpleNamespace(
        pending=0, delivered=8, failed=1, dropped=0,
        retry_attempts=4, retry_exhausted=1,
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        _audit_notification_dispatcher=dispatcher,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_queue_retries"] == 4
    assert snapshot["audit_queue_retry_exhausted"] == 1


@pytest.mark.asyncio
async def test_health_snapshot_and_summary_include_audit_in_flight_delivery():
    dispatcher = SimpleNamespace(
        pending=0, delivered=2, failed=0, dropped=0, retry_attempts=1,
        retry_exhausted=0, oldest_pending_age_seconds=0, in_flight=1,
        in_flight_age_seconds=75,
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, _audit_notification_dispatcher=dispatcher,
        _audit_notification_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_queue_in_flight"] == 1
    assert snapshot["audit_queue_in_flight_age_seconds"] == 75
    _, details = health_summary(snapshot)
    assert "1 in-flight (75s)" in details
    from calypsa.health import health_warnings
    assert any("in flight for 75s" in warning for warning in health_warnings(snapshot))


@pytest.mark.asyncio
async def test_health_snapshot_warns_about_audit_notifications_lost_on_shutdown():
    dispatcher = SimpleNamespace(
        pending=0, delivered=0, failed=0, dropped=0, retry_attempts=0,
        retry_exhausted=0, shutdown_drain_timeouts=1,
        shutdown_abandoned_pending=3, shutdown_interrupted_in_flight=1,
        oldest_pending_age_seconds=0, in_flight=0, in_flight_age_seconds=0,
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, _audit_notification_dispatcher=dispatcher,
        _audit_notification_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_shutdown_drain_timeouts"] == 1
    assert snapshot["audit_shutdown_abandoned_pending"] == 3
    assert snapshot["audit_shutdown_interrupted_in_flight"] == 1
    from calypsa.health import health_warnings
    warnings = health_warnings(snapshot)
    assert any("abandoned during shutdown (3 queued)" in item for item in warnings)
    assert any("outcome unknown" in item for item in warnings)
    _, details = health_summary(snapshot)
    assert "shutdown timeouts 1" in details



@pytest.mark.asyncio
async def test_health_snapshot_includes_audit_delivery_latency_metrics():
    dispatcher = SimpleNamespace(
        pending=0, delivered=4, failed=0, dropped=0,
        oldest_pending_age_seconds=0, in_flight=0, in_flight_age_seconds=0,
        queue_wait_metrics=(3, 12.5, 25.0),
        delivery_duration_metrics=(4, 40.0, 80.0),
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, _audit_notification_dispatcher=dispatcher,
        _audit_notification_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_queue_wait_sample_count"] == 3
    assert snapshot["audit_queue_wait_avg_ms"] == 12.5
    assert snapshot["audit_queue_wait_max_ms"] == 25.0
    assert snapshot["audit_delivery_sample_count"] == 4
    assert snapshot["audit_delivery_avg_ms"] == 40.0
    assert snapshot["audit_delivery_max_ms"] == 80.0
    _, details = health_summary(snapshot)
    assert "queue wait avg/max 12.5/25.0 ms" in details
    assert "delivery avg/max 40.0/80.0 ms" in details



@pytest.mark.asyncio
async def test_health_snapshot_reports_audit_queue_capacity_and_utilization():
    dispatcher = SimpleNamespace(
        pending=400, capacity=500, enqueued=1200, peak_pending=450,
        delivered=700, failed=2, dropped=1,
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, _audit_notification_dispatcher=dispatcher,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_queue_capacity"] == 500
    assert snapshot["audit_queue_utilization_percent"] == 80.0
    assert snapshot["audit_queue_peak_pending"] == 450
    assert snapshot["audit_queue_enqueued"] == 1200
    warnings = health_warnings(snapshot)
    assert any("400/500 pending; 80.0%" in item for item in warnings)
    _, details = health_summary(snapshot)
    assert "400 pending/500 capacity (80.0%; peak 450)" in details
    assert "1200 enqueued" in details


def test_audit_queue_capacity_warning_uses_configured_capacity():
    warnings = health_warnings({
        "database": "connected", "scheduler": "running",
        "audit_queue_pending": 80, "audit_queue_capacity": 100,
        "audit_queue_utilization_percent": 80.0,
        "audit_queue_dropped": 0,
    })
    assert any("80/100 pending; 80.0%" in item for item in warnings)


@pytest.mark.asyncio
async def test_health_snapshot_exposes_latest_audit_delivery_failure() -> None:
    from types import SimpleNamespace
    from calypsa.health import collect_health_snapshot, health_summary

    dispatcher = SimpleNamespace(
        pending=0, capacity=500, enqueued=1, peak_pending=1, delivered=0,
        failed=1, dropped=0, retry_attempts=0, retry_exhausted=0,
        worker_restarts=0, delivery_timeouts=0, last_failure_category="forbidden",
        last_failure_channel_id=789, last_failure_at="2026-12-20T12:00:00+00:00",
        shutdown_drain_timeouts=0, shutdown_abandoned_pending=0,
        shutdown_interrupted_in_flight=0, oldest_pending_age_seconds=0,
        in_flight=0, in_flight_age_seconds=0, queue_wait_metrics=(0, "n/a", "n/a"),
        delivery_duration_metrics=(0, "n/a", "n/a"),
    )
    bot = SimpleNamespace(
        _audit_notification_dispatcher=dispatcher, _audit_notification_task=None,
        _scheduled_worker_task=None, database=None, guilds=[], latency=0.02,
        started_at=0,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_last_failure_category"] == "forbidden"
    assert snapshot["audit_last_failure_channel_id"] == 789
    assert snapshot["audit_last_failure_at"] == "2026-12-20T12:00:00+00:00"
    _, details = health_summary({
        "latency_ms": 20, "guild_count": 0, "uptime_seconds": 0,
        "database": "not configured", "scheduler": "not configured", **snapshot,
    })
    assert "last failure forbidden" in details
    assert "channel 789" in details


def test_health_summary_reports_durable_audit_outbox_backlog_and_failures():
    snapshot = {
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 30,
        "database": "connected", "pool_checked_out": 1,
        "pool_overflow": 0, "scheduler": "running",
        "audit_outbox_pending": 4, "audit_outbox_processing": 1,
        "audit_outbox_failed": 2, "audit_outbox_oldest_age_seconds": 90,
    }
    state, details = health_summary(snapshot)
    assert state == "Degraded"
    assert "durable audit outbox has pending work" in details
    assert "durable audit outbox has failed deliveries (2 total)" in details
    assert "4 pending / 1 processing / 2 failed" in details


@pytest.mark.asyncio
async def test_health_snapshot_reports_pruned_audit_history_count():
    worker = SimpleNamespace(
        total_deleted_delivered=2, total_deleted_failed=3, total_deleted_history=17,
        total_deleted_security_incidents=9,
        last_run_at="2026-12-20T12:00:00+00:00", last_error_at=None,
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None, _audit_outbox_retention_worker=worker,
        _audit_outbox_retention_task=SimpleNamespace(done=lambda: False),
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["audit_retention_deleted_history"] == 17
    assert snapshot["audit_retention_deleted_security_incidents"] == 9
    _, details = health_summary(snapshot)
    assert "17 history events / 9 security incidents" in details


def test_container_memory_usage_reads_cgroup_v2(tmp_path):
    (tmp_path / "memory.max").write_text("1000", encoding="utf-8")
    (tmp_path / "memory.current").write_text("875", encoding="utf-8")
    assert container_memory_usage_percent(str(tmp_path)) == 87.5


def test_container_memory_usage_falls_back_to_cgroup_v1(tmp_path):
    v1 = tmp_path / "v1"
    v1.mkdir()
    (v1 / "memory.limit_in_bytes").write_text("2000", encoding="utf-8")
    (v1 / "memory.usage_in_bytes").write_text("1900", encoding="utf-8")
    assert container_memory_usage_percent(str(tmp_path / "v2"), str(v1)) == 95.0


def test_container_memory_usage_ignores_unlimited_and_unavailable_cgroups(tmp_path):
    (tmp_path / "memory.max").write_text("max", encoding="utf-8")
    (tmp_path / "memory.current").write_text("1024", encoding="utf-8")
    assert container_memory_usage_percent(str(tmp_path), str(tmp_path / "missing")) == "n/a"


def test_container_memory_warning_is_thresholded_and_visible():
    from calypsa.health import health_warnings

    base = {"database": "connected", "scheduler": "running", "container_memory_percent": 89.9}
    assert health_warnings(base) == []
    assert health_warnings({**base, "container_memory_percent": 90.0}) == [
        "container memory usage is high (90.0%)"
    ]
    _, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        "database": "connected", "scheduler": "running",
        "container_memory_percent": 94.2,
    })
    assert "Container memory limit: 94.2%" in details


@pytest.mark.asyncio
async def test_health_snapshot_includes_container_memory_utilization(monkeypatch):
    monkeypatch.setattr("calypsa.health.container_memory_usage_percent", lambda: 72.5)
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["container_memory_percent"] == 72.5


@pytest.mark.asyncio
async def test_health_snapshot_reports_database_pool_capacity_and_utilization():
    class Pool:
        def checkedout(self):
            return 9

        def overflow(self):
            return 1

    class Database:
        engine = SimpleNamespace(pool=Pool())

        async def check_connection(self):
            return None

    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=Database(),
        settings=SimpleNamespace(db_pool_size=8, db_max_overflow=2),
        _scheduled_worker_task=None,
    )
    snapshot = await collect_health_snapshot(bot)
    assert snapshot["pool_capacity"] == 10
    assert snapshot["pool_utilization_percent"] == 90.0
    assert "DB pool capacity: 10 (90.0%)" in health_summary(snapshot)[1]


def test_database_pool_utilization_warning_starts_at_ninety_percent():
    base = {"database": "connected", "scheduler": "running", "pool_utilization_percent": 89.9}
    assert not any("connection pool usage" in item for item in health_warnings(base))
    assert "database connection pool usage is high (90.0%)" in health_warnings(
        {**base, "pool_utilization_percent": 90.0}
    )



def test_temporary_role_expiry_backlog_warning_threshold():
    base = {
        "database": "connected", "scheduler": "running",
        "temporary_role_expiry_worker": "running",
        "temporary_role_expiry_pending": 2,
        "temporary_role_expiry_oldest_age_seconds": 119,
    }
    assert not any("temporary-role expiry backlog" in item for item in health_warnings(base))
    warnings = health_warnings({**base, "temporary_role_expiry_oldest_age_seconds": 120})
    assert "temporary-role expiry backlog is overdue (2 records; oldest 120s)" in warnings
    assert "temporary-role expiry worker is stopped" in health_warnings(
        {**base, "temporary_role_expiry_worker": "stopped"}
    )


@pytest.mark.asyncio
async def test_health_snapshot_reports_overdue_temporary_role_records():
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base, TemporaryDiscordRole

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    class Database:
        def __init__(self):
            self.engine = engine

        async def check_connection(self):
            return None

        def session(self):
            return sessions()

    class RunningTask:
        def done(self):
            return False

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(TemporaryDiscordRole(
                guild_id=123, user_id=456, role_id=789, granted_by=111,
                expires_at=datetime.now(UTC) - timedelta(minutes=3),
            ))
            await session.commit()
        bot = SimpleNamespace(
            started_at=0, latency=0, guilds=[], database=Database(),
            _scheduled_worker_task=None, _role_expiry_task=RunningTask(),
        )
        snapshot = await collect_health_snapshot(bot)
        assert snapshot["temporary_role_expiry_pending"] == 1
        assert snapshot["temporary_role_expiry_oldest_age_seconds"] >= 179
        assert snapshot["temporary_role_expiry_worker"] == "running"
        assert "Temporary-role expiry: 1 overdue" in health_summary(snapshot)[1]
    finally:
        await engine.dispose()


def test_audit_retention_worker_stopped_degrades_health():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_retention_worker": "stopped",
        "audit_retention_last_error": "n/a",
    }
    assert health_warnings(snapshot) == ["audit retention worker is stopped"]
    state, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        **snapshot,
    })
    assert state == "Degraded"
    assert "audit retention worker is stopped" in details


def test_audit_retention_last_error_degrades_health_until_recovered():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_retention_worker": "running",
        "audit_retention_last_error": "2026-12-22T11:30:00+00:00",
    }
    assert health_warnings(snapshot) == [
        "audit retention worker last failed at 2026-12-22T11:30:00+00:00"
    ]
    state, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        **snapshot,
    })
    assert state == "Degraded"
    assert "last error 2026-12-22T11:30:00+00:00" in details


def test_audit_retention_worker_not_configured_with_database_connected_degrades_health():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_retention_worker": "not configured",
        "audit_retention_last_error": "n/a",
    }
    assert health_warnings(snapshot) == ["audit retention worker is not configured"]
    state, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        **snapshot,
    })
    assert state == "Degraded"
    assert "audit retention worker is not configured" in details



def test_audit_retention_worker_warns_when_successful_pass_is_stale():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_retention_worker": "running",
        "audit_retention_last_error": "n/a",
        "audit_retention_last_run_age_seconds": 7201,
        "audit_retention_interval_seconds": 3600,
    }
    assert health_warnings(snapshot) == [
        "audit retention worker has not completed a pass in 7201 seconds"
    ]
    state, details = health_summary({
        "latency_ms": 20, "guild_count": 1, "uptime_seconds": 10,
        **snapshot,
    })
    assert state == "Degraded"
    assert "7201s ago; interval 3600s" in details


def test_audit_retention_worker_does_not_warn_before_first_successful_pass():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_retention_worker": "running",
        "audit_retention_last_error": "n/a",
        "audit_retention_last_run_age_seconds": "n/a",
        "audit_retention_interval_seconds": 3600,
    }
    assert health_warnings(snapshot) == []


def test_audit_retention_worker_stale_threshold_tracks_configured_interval():
    snapshot = {
        "database": "connected", "scheduler": "running",
        "audit_retention_worker": "running",
        "audit_retention_last_error": "n/a",
        "audit_retention_last_run_age_seconds": 7200,
        "audit_retention_interval_seconds": 7200,
    }
    assert health_warnings(snapshot) == []



@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp_mode", ["aware", "naive", "invalid"])
async def test_health_snapshot_calculates_retention_last_success_age(timestamp_mode):
    from datetime import datetime, timedelta, timezone

    last_run = datetime.now(timezone.utc) - timedelta(hours=2)
    if timestamp_mode == "naive":
        last_run_value = last_run.replace(tzinfo=None).isoformat()
    elif timestamp_mode == "invalid":
        last_run_value = "not-a-timestamp"
    else:
        last_run_value = last_run.isoformat()
    worker = SimpleNamespace(
        interval_seconds=1800,
        last_run_at=last_run_value,
        last_error_at=None,
        total_deleted_delivered=0, total_deleted_failed=0,
        total_deleted_history=0, total_deleted_security_incidents=0,
    )
    bot = SimpleNamespace(
        started_at=0, latency=0, guilds=[], database=None,
        _scheduled_worker_task=None,
        _audit_outbox_retention_worker=worker,
        _audit_outbox_retention_task=SimpleNamespace(done=lambda: False),
    )

    snapshot = await collect_health_snapshot(bot)

    assert snapshot["audit_retention_interval_seconds"] == 1800
    if timestamp_mode == "invalid":
        assert snapshot["audit_retention_last_run_age_seconds"] == "n/a"
    else:
        assert snapshot["audit_retention_last_run_age_seconds"] >= 7199
        assert any("has not completed a pass" in warning
                   for warning in health_warnings(snapshot))


def test_scheduled_job_health_warnings_use_overdue_and_recovery_states():
    base = {
        "database": "connected", "scheduler": "running",
        "scheduled_job_due_queued": 2,
        "scheduled_job_oldest_due_age_seconds": 119,
        "scheduled_job_expired_running": 0,
        "scheduled_job_delivery_unknown": 0,
    }
    assert health_warnings(base) == []
    warnings = health_warnings({
        **base,
        "scheduled_job_oldest_due_age_seconds": 120,
        "scheduled_job_expired_running": 1,
        "scheduled_job_delivery_unknown": 1,
    })
    assert "scheduled-job queue is overdue (2 due; oldest 120s)" in warnings
    assert "scheduled jobs have expired worker leases (1)" in warnings
    assert "scheduled message deliveries need operator review (1 outcome unknown)" in warnings


@pytest.mark.asyncio
async def test_health_snapshot_reports_global_scheduled_job_backlog_without_payloads():
    from datetime import UTC, datetime, timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import Base, ScheduledJob

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    class Database:
        def __init__(self):
            self.engine = engine

        async def check_connection(self):
            return None

        def session(self):
            return sessions()

    now = datetime.now(UTC)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add_all([
                ScheduledJob(
                    guild_id=123, job_type="send_message", payload={"content": "private payload"},
                    status="queued", run_at=now - timedelta(minutes=3),
                ),
                ScheduledJob(
                    guild_id=456, job_type="send_message", payload={"content": "future"},
                    status="queued", run_at=now + timedelta(hours=1),
                ),
                ScheduledJob(
                    guild_id=789, job_type="send_message", payload={},
                    status="running", run_at=now - timedelta(minutes=5),
                    lease_token="lease", lease_expires_at=now - timedelta(minutes=2),
                ),
                ScheduledJob(
                    guild_id=123, job_type="send_message", payload={},
                    status="delivery_unknown", run_at=now - timedelta(minutes=4),
                ),
                ScheduledJob(
                    guild_id=456, job_type="send_message", payload={},
                    status="pending_approval", run_at=now + timedelta(hours=2),
                ),
                ScheduledJob(
                    guild_id=789, job_type="send_message", payload={},
                    status="failed", run_at=now - timedelta(minutes=6),
                ),
            ])
            await session.commit()
        bot = SimpleNamespace(
            started_at=0, latency=0, guilds=[], database=Database(),
            _scheduled_worker_task=SimpleNamespace(done=lambda: False),
        )
        snapshot = await collect_health_snapshot(bot)
        assert snapshot["scheduled_job_due_queued"] == 1
        assert snapshot["scheduled_job_oldest_due_age_seconds"] >= 179
        assert snapshot["scheduled_job_pending_approval"] == 1
        assert snapshot["scheduled_job_expired_running"] == 1
        assert snapshot["scheduled_job_failed"] == 1
        assert snapshot["scheduled_job_delivery_unknown"] == 1
        state, details = health_summary(snapshot)
        assert state == "Degraded"
        assert "1 due queued" in details
        assert "1 expired leases" in details
        assert "1 delivery outcome unknown" in details
        assert "private payload" not in details
    finally:
        await engine.dispose()
