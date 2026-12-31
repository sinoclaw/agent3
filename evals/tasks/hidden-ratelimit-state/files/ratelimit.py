"""Token bucket limiter. See SPEC.md."""

from __future__ import annotations


class Limiter:
    """Token bucket with an explicit clock."""

    def __init__(
        self, capacity: float, refill_per_second: float, start: float = 0.0
    ) -> None:
        raise NotImplementedError

    def tokens(self, now: float) -> float:
        """Return the token level at ``now`` without changing any state."""
        raise NotImplementedError

    def allow(self, now: float, cost: float = 1.0) -> bool:
        """Consume ``cost`` tokens at ``now`` if the bucket has enough."""
        raise NotImplementedError
