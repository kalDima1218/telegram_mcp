import time
from collections import deque


class RateLimiter:
    def __init__(self, max_per_minute: int):
        self.max_per_minute = max_per_minute
        self._window_seconds = 60
        self._timestamps: deque[float] = deque()

    def _evict_old(self, now: float) -> None:
        cutoff = now - self._window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()

    def try_acquire(self) -> bool:
        now = time.time()
        self._evict_old(now)
        if len(self._timestamps) < self.max_per_minute:
            self._timestamps.append(now)
            return True
        return False

    def wait_seconds(self) -> float:
        now = time.time()
        self._evict_old(now)
        if len(self._timestamps) < self.max_per_minute:
            return 0.0
        oldest = self._timestamps[0]
        return max(0.0, (oldest + self._window_seconds) - now)
