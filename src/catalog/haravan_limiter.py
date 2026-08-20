"""Leaky-bucket limiter for every outbound Haravan call.

Haravan's own bucket was verified on 2026-08-20: `X-Haravan-Api-Call-Limit:
1/80`, draining at 4 requests per second. This mirrors it at a lower rate so
Phase 03's order pushes still have room — one process-wide bucket shared by the
catalogue sync and the order writer, because two independent limiters at 3 rps
each would together exceed Haravan's 4.

`asyncio.Lock` serialises the accounting, not the requests: the lock is released
before the caller does its IO, so N concurrent callers still overlap on the wire.
"""

import asyncio
import logging

logger = logging.getLogger(__name__)


class LeakyBucketLimiter:
    """Classic leaky bucket: tokens refill at `leak_rate` per second up to `capacity`."""

    def __init__(self, capacity: int, leak_rate: float) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        if leak_rate <= 0:
            raise ValueError("leak_rate must be > 0")
        self.capacity = capacity
        self.leak_rate = leak_rate
        self._tokens = float(capacity)
        # Left unset until the first acquire: the clock is the running loop's,
        # and the limiter is built at import/config time, outside any loop.
        self._updated_at: float | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def _now() -> float:
        # Monotonic: a wall-clock jump (NTP, DST) must not hand out free tokens.
        return asyncio.get_running_loop().time()

    def _refill(self) -> None:
        now = self._now()
        if self._updated_at is None:
            self._updated_at = now
            return
        elapsed = max(0.0, now - self._updated_at)
        self._updated_at = now
        self._tokens = min(self.capacity, self._tokens + elapsed * self.leak_rate)

    async def acquire(self) -> None:
        """Block until one token is available, then spend it."""
        while True:
            async with self._lock:
                self._refill()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                deficit = 1.0 - self._tokens
                wait_for = deficit / self.leak_rate
            await asyncio.sleep(wait_for)

    async def pause(self, seconds: float) -> None:
        """Drain the bucket and wait — used when Haravan answers 429.

        Draining matters: after a `Retry-After` the remaining local tokens are a
        lie, and spending them immediately walks straight back into the 429.
        """
        async with self._lock:
            self._tokens = 0.0
            self._updated_at = self._now()
        logger.warning("haravan_rate_limited", extra={"pause_seconds": round(seconds, 2)})
        await asyncio.sleep(seconds)

    async def __aenter__(self) -> "LeakyBucketLimiter":
        await self.acquire()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


_shared: LeakyBucketLimiter | None = None
_shared_signature: tuple[int, float] | None = None


def get_shared_limiter(capacity: int, leak_rate: float) -> LeakyBucketLimiter:
    """One bucket per process, rebuilt when the published config changes it.

    Rebuilding drops the accumulated tokens, which is the safe direction: the new
    bucket starts full only in the sense of its own (possibly lower) capacity, and
    a config change is rare enough that the transient is irrelevant.
    """
    global _shared, _shared_signature
    signature = (capacity, leak_rate)
    if _shared is None or _shared_signature != signature:
        _shared = LeakyBucketLimiter(capacity=capacity, leak_rate=leak_rate)
        _shared_signature = signature
        logger.info("haravan_limiter_configured", extra={"capacity": capacity, "rps": leak_rate})
    return _shared


def reset_shared_limiter() -> None:
    """Test hook: forget the process-wide bucket between cases."""
    global _shared, _shared_signature
    _shared = None
    _shared_signature = None
