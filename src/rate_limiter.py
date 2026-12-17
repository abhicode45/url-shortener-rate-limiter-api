"""Thread-safe Token Bucket rate limiter with O(1) amortized client lookup."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class BucketState:
    tokens: float
    last_refill: float


class TokenBucketRateLimiter:
    """Per-key token bucket rate limiter supporting burst capacity and steady refill."""

    def __init__(
        self,
        capacity: int = 15,
        refill_rate_per_sec: float = 0.5,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if refill_rate_per_sec <= 0:
            raise ValueError("refill_rate_per_sec must be positive")

        self.capacity = float(capacity)
        self.refill_rate = float(refill_rate_per_sec)
        self._clock = clock or time.monotonic
        self._buckets: dict[str, BucketState] = {}
        self._lock = threading.Lock()

    def allow_request(self, client_key: str, cost: float = 1.0) -> tuple[bool, dict[str, float]]:
        """Consume `cost` tokens if available; return (allowed, metadata)."""
        now = self._clock()
        with self._lock:
            state = self._buckets.get(client_key)
            if state is None:
                state = BucketState(tokens=self.capacity, last_refill=now)
                self._buckets[client_key] = state
            else:
                elapsed = max(0.0, now - state.last_refill)
                state.tokens = min(self.capacity, state.tokens + elapsed * self.refill_rate)
                state.last_refill = now

            if state.tokens >= cost:
                state.tokens -= cost
                return True, {
                    "remaining_tokens": round(state.tokens, 2),
                    "capacity": self.capacity,
                    "retry_after_sec": 0.0,
                }

            deficit = cost - state.tokens
            retry_after = deficit / self.refill_rate
            return False, {
                "remaining_tokens": round(state.tokens, 2),
                "capacity": self.capacity,
                "retry_after_sec": round(retry_after, 2),
            }
