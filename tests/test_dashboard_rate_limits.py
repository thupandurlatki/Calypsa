from __future__ import annotations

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
