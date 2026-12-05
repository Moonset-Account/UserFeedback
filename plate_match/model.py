"""Domain model for matching a detached nameplate against punching tooling batches.

Model assumptions (derived from the task statement):

* Every tooling batch carries three workpiece-common errors:
  a horizontal offset ``tx``, a vertical offset ``ty`` and a tool wear ``w``.
* A labeled hole has an exact nominal center ``(x, y)`` and a nominal
  diameter ``diameter``.  Individual labeled holes may be un-punched, so a
  label is allowed to remain unmatched.
* A real (observed) hole has an exact, legible center and a measured diameter
  *interval* ``[diameter_low, diameter_high]``.  Every real hole must be
  matched one-to-one against a distinct labeled hole (injective matching).
* The additive diameter model is ``measured_diameter = nominal_diameter + w``.
  For a single pairing the wear is therefore feasible on the interval
  ``[diameter_low - nominal, diameter_high - nominal]``.  A complete solution
  requires the intersection over all pairings to be non-empty.
* The fixture permits four orientations (0/90/180/270 degrees).  For a chosen
  orientation each pairing must agree on the same ``(tx, ty)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Tuple


class WearDirection(Enum):
    """Wear sign required by a single hole pairing."""

    POSITIVE = "positive"   # whole feasible wear interval lies above zero (w > 0)
    NEGATIVE = "negative"   # whole feasible wear interval lies below zero (w < 0)
    NEUTRAL = "neutral"     # feasible interval contains zero (w == 0 is possible)


@dataclass(frozen=True)
class Interval:
    """Closed real interval ``[low, high]`` with ``low <= high``."""

    low: float
    high: float

    def __post_init__(self) -> None:
        if self.low > self.high:
            raise ValueError(f"interval low {self.low!r} > high {self.high!r}")

    def contains(self, value: float, tol: float = 1e-12) -> bool:
        return (self.low - tol) <= value <= (self.high + tol)

    @staticmethod
    def intersect(intervals, tol: float = 1e-12):
        """Intersect a non-empty iterable of intervals.

        Returns ``None`` when the intersection is empty, otherwise the
        (possibly point-like) intersection interval.  Endpoints touching
        within ``tol`` count as a non-empty intersection.
        """
        items = list(intervals)
        if not items:
            raise ValueError("cannot intersect an empty set of intervals")
        low = max(item.low for item in items)
        high = min(item.high for item in items)
        if low - tol <= high:
            if low > high:  # numerical fuzz: snap to the touching point
                point = (low + high) / 2.0
                return Interval(point, point)
            return Interval(low, high)
        return None


@dataclass(frozen=True)
class LabeledHole:
    """A labeled nominal hole position on a tooling batch."""

    label: str
    x: float
    y: float
    diameter: float

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not self.label:
            raise ValueError("label must be a non-empty string")
        if self.diameter <= 0:
            raise ValueError(f"nominal diameter must be positive, got {self.diameter!r}")


@dataclass(frozen=True)
class ToolingBatch:
    """A candidate tooling batch: an id plus its labeled holes."""

    batch_id: str
    holes: Tuple[LabeledHole, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.batch_id, str) or not self.batch_id:
            raise ValueError("batch_id must be a non-empty string")
        if not self.holes:
            raise ValueError("tooling batch must contain at least one labeled hole")
        labels = [hole.label for hole in self.holes]
        if len(set(labels)) != len(labels):
            raise ValueError(f"duplicate hole labels in batch {self.batch_id!r}: {labels}")
        # dataclass is frozen; coerce/validate the container once.
        object.__setattr__(self, "holes", tuple(self.holes))


@dataclass(frozen=True)
class RealHole:
    """A legible physical hole: exact center plus measured diameter interval."""

    real_id: str
    x: float
    y: float
    diameter_low: float
    diameter_high: float

    def __post_init__(self) -> None:
        if not isinstance(self.real_id, str) or not self.real_id:
            raise ValueError("real_id must be a non-empty string")
        if self.diameter_low <= 0 or self.diameter_high <= 0:
            raise ValueError("diameter bounds must be positive")
        if self.diameter_low > self.diameter_high:
            raise ValueError(
                f"diameter_low {self.diameter_low!r} > diameter_high {self.diameter_high!r}"
            )

    @property
    def diameter_interval(self) -> Interval:
        return Interval(self.diameter_low, self.diameter_high)


@dataclass(frozen=True)
class HolePairing:
    """One matched pair: a real hole assigned to a labeled hole."""

    real_id: str
    label: str
    wear_interval: Interval
    wear_direction: WearDirection


@dataclass(frozen=True)
class MatchSolution:
    """One feasible bijection (partial over labels, total over real holes).

    ``tx`` and ``ty`` are the common horizontal/vertical offsets for this
    orientation; with exact hole centers they are point values and are also
    exposed as degenerate intervals ``[tx, tx]`` / ``[ty, ty]`` in
    ``translation_x`` / ``translation_y``.
    """

    orientation_name: str
    tx: float
    ty: float
    wear_interval: Interval
    pairings: Tuple[HolePairing, ...]

    @property
    def translation_x(self) -> Interval:
        return Interval(self.tx, self.tx)

    @property
    def translation_y(self) -> Interval:
        return Interval(self.ty, self.ty)

    def label_of(self, real_id: str) -> str:
        for pairing in self.pairings:
            if pairing.real_id == real_id:
                return pairing.label
        raise KeyError(real_id)


# Reason codes recorded on BatchMatchResult.exclusions.
REASON_NO_INJECTIVE_ASSIGNMENT = "no_injective_assignment"
REASON_TRANSLATION_MISMATCH = "translation_mismatch"
REASON_OPPOSITE_WEAR_DIRECTION = "opposite_wear_direction"
REASON_EMPTY_WEAR_INTERSECTION = "empty_wear_intersection"


@dataclass(frozen=True)
class Exclusion:
    """Diagnostic entry explaining why an orientation yielded no solution."""

    orientation_name: str
    reason: str
    detail: str
    real_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class BatchMatchResult:
    """Result for one candidate batch.

    ``feasible`` is True when at least one solution exists.  ``determined``
    maps a real hole id to its label when that assignment is identical across
    every feasible solution; real holes appearing in ``ambiguous`` admit more
    than one label.  The feasible ranges of the three common errors are the
    envelope over all solutions: ``tx_range``/``ty_range`` are degenerate
    point intervals per solution but may widen across solutions, while
    ``wear_range`` is the convex envelope of the per-solution wear intervals.
    """

    batch_id: str
    feasible: bool
    solutions: Tuple[MatchSolution, ...]
    determined: dict
    ambiguous: Tuple[str, ...]
    tx_range: Interval | None
    ty_range: Interval | None
    wear_range: Interval | None
    exclusions: Tuple[Exclusion, ...] = field(default_factory=tuple)
