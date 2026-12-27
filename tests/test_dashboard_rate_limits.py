from __future__ import annotations

import asyncio

import pytest

from calypsa.dashboard_rate_limits import DashboardRateLimiter


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_enforces_window_and_exact_expiry_boundary():
    now = [100.0]
    limiter = DashboardRateLimiter(clock=lambda: now[0], max_keys=10)

    assert await limiter.consume("oauth:192.0.2.1", limit=2, window_seconds=10) == (True, 0)
    now[0] = 101.0
    assert await limiter.consume("oauth:192.0.2.1", limit=2, window_seconds=10) == (True, 0)
    allowed, retry_after = await limiter.consume("oauth:192.0.2.1", limit=2, window_seconds=10)
    assert allowed is False
    assert retry_after == 9

    now[0] = 110.0
    assert await limiter.consume("oauth:192.0.2.1", limit=2, window_seconds=10) == (True, 0)


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_isolates_keys_and_bounds_key_growth():
    now = [50.0]
    limiter = DashboardRateLimiter(clock=lambda: now[0], max_keys=2)

    assert await limiter.consume("login:192.0.2.1", limit=1, window_seconds=60) == (True, 0)
    assert await limiter.consume("login:192.0.2.2", limit=1, window_seconds=60) == (True, 0)
    assert await limiter.consume("login:192.0.2.3", limit=1, window_seconds=60) == (False, 60)

    now[0] = 110.0
    assert await limiter.consume("login:192.0.2.3", limit=1, window_seconds=60) == (True, 0)


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_rejects_invalid_configuration():
    limiter = DashboardRateLimiter()
    with pytest.raises(ValueError):
        await limiter.consume("", limit=1, window_seconds=10)
    with pytest.raises(ValueError):
        await limiter.consume("login", limit=0, window_seconds=10)
    with pytest.raises(ValueError):
        await limiter.consume("login", limit=1, window_seconds=0)



@pytest.mark.asyncio
async def test_dashboard_rate_limiter_is_atomic_under_concurrent_requests():
    import asyncio

    limiter = DashboardRateLimiter()
    results = await asyncio.gather(*(
        limiter.consume("oauth:192.0.2.20", limit=7, window_seconds=60)
        for _ in range(100)
    ))

    assert sum(allowed for allowed, _retry_after in results) == 7
    assert sum(not allowed for allowed, _retry_after in results) == 93
    assert all(retry_after >= 1 for allowed, retry_after in results if not allowed)


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_rejects_boolean_and_non_integer_limits():
    with pytest.raises(ValueError):
        DashboardRateLimiter(max_keys=True)
    with pytest.raises(ValueError):
        DashboardRateLimiter(max_keys=1.5)

    limiter = DashboardRateLimiter()
    for limit, window_seconds in ((True, 10), (1, False), (1.5, 10), (1, 2.5)):
        with pytest.raises(ValueError):
            await limiter.consume("oauth:192.0.2.21", limit=limit, window_seconds=window_seconds)



@pytest.mark.asyncio
async def test_dashboard_rate_limiter_timestamps_requests_after_lock_acquisition():
    class ControlledClock:
        def __init__(self) -> None:
            self.value = 0.0

        def __call__(self) -> float:
            return self.value

    clock = ControlledClock()
    limiter = DashboardRateLimiter(clock=clock)
    await limiter._lock.acquire()
    pending = asyncio.create_task(
        limiter.consume("oauth:192.0.2.22", limit=2, window_seconds=10),
    )
    await asyncio.sleep(0)
    clock.value = 100.0
    limiter._lock.release()

    allowed, retry_after = await pending
    assert allowed is True
    assert retry_after == 0
    assert list(limiter._buckets["oauth:192.0.2.22"]) == [100.0]


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_rejects_nonfinite_and_backwards_clock_readings():
    now = [1.0]
    limiter = DashboardRateLimiter(clock=lambda: now[0])

    assert await limiter.consume("oauth:clock", limit=2, window_seconds=10) == (True, 0)

    now[0] = float("nan")
    with pytest.raises(ValueError, match="finite numeric timestamp"):
        await limiter.consume("oauth:clock", limit=2, window_seconds=10)

    now[0] = float("inf")
    with pytest.raises(ValueError, match="finite numeric timestamp"):
        await limiter.consume("oauth:clock", limit=2, window_seconds=10)

    now[0] = 0.5
    with pytest.raises(ValueError, match="monotonic"):
        await limiter.consume("oauth:clock", limit=2, window_seconds=10)

    # Invalid clock readings must not poison the last accepted timestamp or bucket.
    now[0] = 2.0
    assert await limiter.consume("oauth:clock", limit=2, window_seconds=10) == (True, 0)


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_rejects_boolean_clock_reading():
    limiter = DashboardRateLimiter(clock=lambda: True)
    with pytest.raises(ValueError, match="finite numeric timestamp"):
        await limiter.consume("oauth:clock", limit=1, window_seconds=10)


@pytest.mark.asyncio
async def test_dashboard_rate_limiter_preserves_active_buckets_at_large_finite_clock_origins():
    now = [1e308]
    limiter = DashboardRateLimiter(clock=lambda: now[0], max_keys=1)

    assert await limiter.consume("active", limit=1, window_seconds=60) == (True, 0)
    assert await limiter.consume("active", limit=1, window_seconds=60) == (False, 60)
    # Capacity cleanup must not mistake the active bucket for an expired one.
    assert await limiter.consume("new-key", limit=1, window_seconds=60) == (False, 60)



@pytest.mark.asyncio
async def test_capacity_cleanup_uses_each_buckets_own_window():
    now = [0.0]
    limiter = DashboardRateLimiter(clock=lambda: now[0], max_keys=2)

    # The long-lived bucket must remain active when a different route with a
    # shorter window needs to make room for a new key.
    assert await limiter.consume("oauth:long", limit=1, window_seconds=60) == (True, 0)
    assert await limiter.consume("login:short", limit=1, window_seconds=5) == (True, 0)

    now[0] = 10.0
    assert await limiter.consume("other:new", limit=1, window_seconds=5) == (True, 0)
    assert "oauth:long" in limiter._buckets
    assert "login:short" not in limiter._buckets

    # The original 60-second policy still blocks the active key.
    assert await limiter.consume("oauth:long", limit=1, window_seconds=60) == (False, 50)


@pytest.mark.asyncio
async def test_capacity_cleanup_removes_window_metadata_with_expired_buckets():
    now = [0.0]
    limiter = DashboardRateLimiter(clock=lambda: now[0], max_keys=1)

    assert await limiter.consume("old", limit=1, window_seconds=5) == (True, 0)
    now[0] = 5.0
    assert await limiter.consume("new", limit=1, window_seconds=5) == (True, 0)
    assert set(limiter._bucket_windows) == {"new"}
