"""Controllable logical clock.

The lab never sleeps in real time: every timestamp is an integer tick that the
test/demo advances explicitly, which makes message ordering fully reproducible.
"""

from __future__ import annotations


class ControlledClock:
    """Monotonic logical clock measured in integer ticks."""

    def __init__(self, start: int = 0) -> None:
        if start < 0:
            raise ValueError("clock start must be non-negative")
        self._now = int(start)

    @property
    def now(self) -> int:
        return self._now

    def advance(self, ticks: int = 1) -> int:
        """Advance the clock by ``ticks`` (must be >= 0) and return new time."""
        ticks = int(ticks)
        if ticks < 0:
            raise ValueError("cannot move clock backwards")
        self._now += ticks
        return self._now

    def set(self, value: int) -> int:
        """Set the clock to an absolute tick (used by scripts)."""
        value = int(value)
        if value < self._now:
            raise ValueError("cannot move clock backwards")
        self._now = value
        return self._now

    def __repr__(self) -> str:
        return f"ControlledClock(now={self._now})"
