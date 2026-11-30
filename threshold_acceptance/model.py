"""Core data model: decisions, intervals, sites, thresholds and trials.

The reader is a two-threshold, one-retry device shared by every site:

1. The first reading is taken.
2. If it is at or above ``accept_at`` the trial is accepted.
3. Otherwise one retry is made and the second reading is taken.
4. If both readings are strictly below ``reject_below`` the trial is rejected.
5. Everything else goes to manual review.

A trial that only yields a single reading cannot satisfy "both readings are
below the reject line", so a single below-accept reading is manual review.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Sequence, Union

from .errors import ThresholdError


class Decision(str, Enum):
    """Outcome of one trial."""

    ACCEPT = "accept"
    REJECT = "reject"
    MANUAL = "manual"


def require_int(value: object, label: str, *, minimum: int | None = None) -> int:
    """Validate that ``value`` is a real ``int`` (not ``bool``) and in range."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ThresholdError(f"{label} must be an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ThresholdError(f"{label} must be >= {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Interval:
    """Closed integer interval of *raw* similarity readings for one trial."""

    low: int
    high: int

    def __post_init__(self) -> None:
        low = require_int(self.low, "interval.low")
        high = require_int(self.high, "interval.high")
        if low > high:
            raise ThresholdError(
                f"interval.low ({low}) must be <= interval.high ({high})"
            )
        object.__setattr__(self, "low", low)
        object.__setattr__(self, "high", high)

    def __contains__(self, value: object) -> bool:
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and self.low <= value <= self.high
        )


@dataclass(frozen=True)
class Site:
    """A site sharing the global threshold pair.

    ``max_false_accepts`` is that site's worst-case false-accept limit.
    """

    name: str
    max_false_accepts: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ThresholdError("site.name must be a non-empty string")
        object.__setattr__(
            self,
            "max_false_accepts",
            require_int(self.max_false_accepts, "site.max_false_accepts", minimum=0),
        )


@dataclass(frozen=True)
class Thresholds:
    """One candidate ``(accept_at, reject_below)`` threshold pair."""

    accept_at: int
    reject_below: int

    def __post_init__(self) -> None:
        accept = require_int(self.accept_at, "thresholds.accept_at")
        reject = require_int(self.reject_below, "thresholds.reject_below")
        if reject > accept:
            raise ThresholdError(
                "reject_below must be <= accept_at "
                f"(got accept_at={accept}, reject_below={reject})"
            )
        object.__setattr__(self, "accept_at", accept)
        object.__setattr__(self, "reject_below", reject)

    def __iter__(self):
        yield self.accept_at
        yield self.reject_below


ThresholdEntry = Union[Thresholds, Sequence[int]]


def coerce_thresholds(entry: object) -> Thresholds:
    """Normalise a table entry (``Thresholds`` or a 2-item sequence)."""

    if isinstance(entry, Thresholds):
        return entry
    if isinstance(entry, (str, bytes)) or not isinstance(entry, Sequence):
        raise ThresholdError(f"invalid threshold table entry: {entry!r}")
    if len(entry) != 2:
        raise ThresholdError(
            f"threshold table entries need exactly 2 items, got {entry!r}"
        )
    accept, reject = entry
    return Thresholds(accept_at=accept, reject_below=reject)


@dataclass(frozen=True)
class Trial:
    """One synthetic comparison supplied by the calibration group.

    ``attempts`` is how many readings the calibration trial allows: ``1``
    means a single reading (no retry), ``2`` (or more) means one retry is
    available whenever the first reading is below the accept line.  The
    protocol permits at most one retry, so any value ``>= 2`` behaves as
    ``2``; the stored value is kept as supplied.
    """

    site: str
    genuine: bool
    interval: Interval
    attempts: int = 2

    def __post_init__(self) -> None:
        if not isinstance(self.site, str) or not self.site:
            raise ThresholdError("trial.site must be a non-empty string")
        if not isinstance(self.genuine, bool):
            raise ThresholdError(f"trial.genuine must be a bool, got {self.genuine!r}")
        interval = self.interval
        if isinstance(interval, (tuple, list)) and len(interval) == 2:
            interval = Interval(low=interval[0], high=interval[1])
        if not isinstance(interval, Interval):
            raise ThresholdError(
                "trial.interval must be an Interval or a 2-item sequence, "
                f"got {interval!r}"
            )
        attempts = require_int(self.attempts, "trial.attempts", minimum=1)
        object.__setattr__(self, "interval", interval)
        object.__setattr__(self, "attempts", attempts)

    @property
    def can_retry(self) -> bool:
        """Whether a second reading is available when the first misses."""

        return self.attempts >= 2


def decide(readings: Sequence[int], thresholds: Thresholds) -> Decision:
    """Apply the reader policy to one trial's *effective* readings.

    ``readings`` holds the post-bias values actually seen by the policy:
    one entry for a single read, two entries when a retry happened.
    """

    if isinstance(readings, (str, bytes)) or not isinstance(readings, Sequence):
        raise ThresholdError(
            f"readings must be a sequence of integers, got {readings!r}"
        )
    if not 1 <= len(readings) <= 2:
        raise ThresholdError(
            f"readings must contain 1 or 2 integers, got {len(readings)}"
        )
    values = [
        require_int(value, f"readings[{index}]")
        for index, value in enumerate(readings)
    ]
    if values[0] >= thresholds.accept_at:
        return Decision.ACCEPT
    if len(values) == 1:
        return Decision.MANUAL
    if values[1] >= thresholds.accept_at:
        return Decision.ACCEPT
    if values[0] < thresholds.reject_below and values[1] < thresholds.reject_below:
        return Decision.REJECT
    return Decision.MANUAL
