"""Token bucket limiter. See SPEC.md."""

from __future__ import annotations


class Limiter:
    """Token bucket with an explicit clock."""

    def __init__(
        self, capacity: float, refill_per_second: float, start: float = 0.0
    ) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be > 0")
        if refill_per_second < 0:
            raise ValueError("refill_per_second must be >= 0")
        self.capacity = capacity
        self.refill_per_second = refill_per_second
        self.start = start
        self._level = float(capacity)
        self._last = float(start)

    def _level_at(self, now: float) -> float:
        if now < self._last:
            raise ValueError("time went backwards")
        return min(
            self.capacity, self._level + (now - self._last) * self.refill_per_second
        )

    def tokens(self, now: float) -> float:
        """Return the token level at ``now`` without changing any state."""
        return self._level_at(now)

    def allow(self, now: float, cost: float = 1.0) -> bool:
        """Consume ``cost`` tokens at ``now`` if the bucket has enough."""
        if cost <= 0:
            raise ValueError("cost must be > 0")
        level = self._level_at(now)
        self._level = level
        self._last = now
        if cost > self.capacity:
            return False
        if level >= cost:
            self._level = level - cost
            return True
        return False
