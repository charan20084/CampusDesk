from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import Request

from app.core.exceptions import AppException


class RateLimitExceededError(AppException):
    def __init__(self, message: str = "Too many requests; please try again later") -> None:
        super().__init__(message=message, status_code=429, code="RATE_LIMITED")


class InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter with bounded memory for single-instance deployments."""

    def __init__(self, max_buckets: int = 10000) -> None:
        self._buckets: dict[str, tuple[deque[float], int]] = {}
        self._max_buckets = max_buckets
        self._lock = threading.Lock()

    def check(self, key: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            entry = self._buckets.get(key)
            if entry is not None:
                bucket, _ = entry
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                if not bucket:
                    del self._buckets[key]
                    entry = None

            if entry is None:
                if len(self._buckets) >= self._max_buckets:
                    self._prune_locked(now)
                bucket = deque()
                self._buckets[key] = (bucket, window_seconds)
            else:
                bucket, _ = entry
                self._buckets[key] = (bucket, window_seconds)

            if len(bucket) >= max_requests:
                raise RateLimitExceededError()
            bucket.append(now)

    def _prune_locked(self, now: float) -> None:
        expired_keys = [
            k
            for k, (bucket, win) in self._buckets.items()
            if not bucket or bucket[-1] <= now - win
        ]
        for k in expired_keys:
            del self._buckets[k]

        # If still at capacity under a unique-IP flood, evict oldest entries
        while len(self._buckets) >= self._max_buckets:
            oldest_key = next(iter(self._buckets))
            del self._buckets[oldest_key]

    def bucket_count(self) -> int:
        with self._lock:
            return len(self._buckets)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = InMemoryRateLimiter()


def rate_limit(scope: str, max_requests: int = 20, window_seconds: int = 60):
    """FastAPI dependency enforcing per-IP sliding-window rate limiting.

    Note: Uses request.client.host directly without trusting forwarded headers.
    """

    def _dependency(request: Request) -> None:
        client_host = request.client.host if request.client else "unknown"
        rate_limiter.check(f"{scope}:{client_host}", max_requests=max_requests, window_seconds=window_seconds)

    return _dependency
