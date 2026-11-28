"""Half-open/closed continuous-time interval over integer decisecond ticks.

Time is internally measured in *deciseconds* (1 ds = 0.1 s). Endpoints are
integer decisecond values while the real time line is continuous, so every
endpoint may independently be inclusive or exclusive.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Interval:
    """A continuous interval on the real time line.

    Attributes:
        lo: Lower endpoint in deciseconds.
        hi: Upper endpoint in deciseconds.
        lo_inclusive: Whether ``lo`` belongs to the interval.
        hi_inclusive: Whether ``hi`` belongs to the interval.
    """

    lo: int
    hi: int
    lo_inclusive: bool = True
    hi_inclusive: bool = False

    def __post_init__(self) -> None:
        if self.lo > self.hi:
            raise ValueError(f"interval endpoints out of order: {self.lo} > {self.hi}")

    @property
    def is_empty(self) -> bool:
        """An interval is empty only when it degenerates to an excluded point."""
        if self.lo != self.hi:
            return False
        return not (self.lo_inclusive and self.hi_inclusive)

    def contains(self, point: int) -> bool:
        """Return whether an integer-decisecond point belongs to the interval."""
        if point == self.lo:
            return self.lo_inclusive
        if point == self.hi:
            return self.hi_inclusive
        return self.lo < point < self.hi

    def intersect(self, other: "Interval") -> "Interval":
        """Return the intersection of two intervals (possibly empty)."""
        if self.lo > other.lo:
            lo, lo_inclusive = self.lo, self.lo_inclusive
        elif self.lo < other.lo:
            lo, lo_inclusive = other.lo, other.lo_inclusive
        else:
            lo = self.lo
            lo_inclusive = self.lo_inclusive and other.lo_inclusive

        if self.hi < other.hi:
            hi, hi_inclusive = self.hi, self.hi_inclusive
        elif self.hi > other.hi:
            hi, hi_inclusive = other.hi, other.hi_inclusive
        else:
            hi = self.hi
            hi_inclusive = self.hi_inclusive and other.hi_inclusive

        if lo > hi:
            # Disjoint intervals: return a canonical empty interval placed at
            # the geometric touch point (or the lower selected endpoint).
            return Interval(hi, hi, lo_inclusive=False, hi_inclusive=False)
        if lo == hi and not (lo_inclusive and hi_inclusive):
            return Interval(lo, hi, lo_inclusive=lo_inclusive, hi_inclusive=hi_inclusive)
        return Interval(lo, hi, lo_inclusive, hi_inclusive)

    def is_subset_of(self, other: "Interval") -> bool:
        """Return whether ``self`` is a subset of ``other`` on the real line."""
        if self.is_empty:
            return True
        if other.is_empty:
            return False
        if self.lo < other.lo:
            return False
        if self.lo == other.lo and self.lo_inclusive and not other.lo_inclusive:
            return False
        if self.hi > other.hi:
            return False
        if self.hi == other.hi and self.hi_inclusive and not other.hi_inclusive:
            return False
        return True

    def to_seconds(self) -> tuple[float, float, bool, bool]:
        """Return ``(lo_seconds, hi_seconds, lo_inclusive, hi_inclusive)``."""
        return self.lo / 10.0, self.hi / 10.0, self.lo_inclusive, self.hi_inclusive

    def __str__(self) -> str:
        lbr = "[" if self.lo_inclusive else "("
        rbr = "]" if self.hi_inclusive else ")"
        return f"{lbr}{self.lo / 10.0:g}s, {self.hi / 10.0:g}s{rbr}"
