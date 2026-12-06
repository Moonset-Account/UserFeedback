"""Deterministic clock helper for offline, synthetic test scenarios."""

from __future__ import annotations

from collections.abc import Callable


class ManualClock:
    """A manually advanced monotonic clock.

    The coordinator accepts any zero-argument callable returning a float
    timestamp, so tests can also pass ``time.monotonic`` or their own fake.
    """

    def __init__(self, start: float = 0.0) -> None:
        self._now = float(start)

    def now(self) -> float:
        return self._now

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("cannot advance the clock backwards")
        self._now += float(seconds)
        return self._now

    def set(self, value: float) -> float:
        self._now = float(value)
        return self._now


Clock = Callable[[], float]
