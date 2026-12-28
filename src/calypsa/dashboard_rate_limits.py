from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable


class DashboardRateLimiter:
    """Bounded per-process sliding-window limiter for sensitive dashboard routes."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        if isinstance(max_keys, bool) or not isinstance(max_keys, int) or max_keys < 1:
            raise ValueError("max_keys must be a positive integer.")
        self.clock = clock
        self.max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}
        # Remember the longest window seen for each key so capacity cleanup
        # never evicts an active bucket using an unrelated request's shorter window.
        self._bucket_windows: dict[str, int] = {}
        self._lock = asyncio.Lock()
        self._last_now: float | None = None

    async def consume(
        self, key: str, *, limit: int, window_seconds: int,
    ) -> tuple[bool, int]:
        if (
            not isinstance(key, str) or not key
            or isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
            or isinstance(window_seconds, bool)
            or not isinstance(window_seconds, int) or window_seconds < 1
        ):
            raise ValueError("Rate-limit key, limit and window must be valid positive values.")
        async with self._lock:
            # Timestamp inside the critical section so deque order always
            # matches lock acquisition order under concurrent requests.
            raw_now = self.clock()
            if (
                isinstance(raw_now, bool)
                or not isinstance(raw_now, (int, float))
                or not math.isfinite(raw_now)
            ):
                raise ValueError("Rate limiter clock must return a finite numeric timestamp.")
            now = float(raw_now)
            if self._last_now is not None and now < self._last_now:
                raise ValueError("Rate limiter clock must be monotonic and cannot move backwards.")
            self._last_now = now
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    expired = [
                        existing for existing, timestamps in self._buckets.items()
                        if not timestamps
                        or now - timestamps[-1] >= self._bucket_windows[existing]
                    ]
                    for existing in expired:
                        self._buckets.pop(existing, None)
                        self._bucket_windows.pop(existing, None)
                    if len(self._buckets) >= self.max_keys:
                        return False, window_seconds
                bucket = deque()
                self._buckets[key] = bucket
                self._bucket_windows[key] = window_seconds
            else:
                self._bucket_windows[key] = max(
                    self._bucket_windows[key], window_seconds,
                )
            while bucket and now - bucket[0] >= window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0
