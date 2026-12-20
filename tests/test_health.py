from calypsa.health import format_uptime, health_summary


def test_format_uptime_uses_compact_units():
    assert format_uptime(0) == "0s"
    assert format_uptime(65) == "1m 5s"
    assert format_uptime(90061) == "1d 1h 1m 1s"


def test_health_summary_reports_degraded_database_without_exposing_errors():
    state, details = health_summary({
        "latency_ms": 42,
        "guild_count": 3,
        "uptime_seconds": 65,
        "database": "unavailable",
        "scheduler": "stopped",
    })
    assert state == "Degraded"
    assert "Gateway latency: 42 ms" in details
    assert "Database: unavailable" in details
    assert "Traceback" not in details


def test_health_summary_reports_operational_when_required_services_are_healthy():
    state, details = health_summary({
        "latency_ms": 18,
        "guild_count": 1,
        "uptime_seconds": 12,
        "database": "connected",
        "scheduler": "running",
    })
    assert state == "Operational"
    assert "Scheduler worker: running" in details
