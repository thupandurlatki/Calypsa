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
        if max_keys < 1:
            raise ValueError("max_keys must be positive.")
        self.clock = clock
        self.max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def consume(
        self, key: str, *, limit: int, window_seconds: int,
    ) -> tuple[bool, int]:
        if not key or limit < 1 or window_seconds < 1:
            raise ValueError("Rate-limit key, limit and window must be valid.")
        now = self.clock()
        cutoff = now - window_seconds
        async with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    expired = [
                        existing for existing, timestamps in self._buckets.items()
                        if not timestamps or timestamps[-1] <= cutoff
                    ]
                    for existing in expired:
                        self._buckets.pop(existing, None)
                    if len(self._buckets) >= self.max_keys:
                        return False, window_seconds
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0
