"""Conservative distance determination for near-field identity verification.

The implementation is exact: every boundary, tick-derived quantity and
verdict comparison uses :class:`fractions.Fraction` (no floating point).

Physical / logical model
------------------------
For round ``i`` the reader stamps the challenge send time ``a_i`` and the
authenticated response receipt time ``b_i`` with a counter whose readings
are residues modulo ``modulus`` (``M``).  If ``w_i`` counter wraparounds
happen between the two reads, with ``0 <= w_i <= max_wraps``, the elapsed
number of ticks is

    E_i(w_i) = b_i - a_i + w_i * M,

and candidates with ``E_i < 0`` are discarded (a response cannot precede
its challenge).  The value ``w_i`` is exactly the number of rollover events
crossed between the two stamps (including a rollover landing on the boundary).

One session shares one clock scale.  The tick duration ``s`` (seconds per
tick) is either an exact rational or belongs to a common calibrated range
``[s_lo, s_hi]``; the same ``s`` applies to every round.  Each round has its
own transponder processing delay ``p_i``, independently chosen inside the
calibrated interval ``[p_lo, p_hi]``.  With propagation speed ``v > 0`` the
round-trip relation is

    E_i * s = 2 * D / v + p_i.

For a fixed wrap-count combination ``(w_1, ..., w_n)`` the feasible
``(s, D)`` set is the intersection of linear half-planes, i.e. a convex
polygon; its projection onto the distance axis is one closed rational
interval.  The global feasible distance set is the union of those intervals
over all wrap combinations, merged into maximal closed intervals (touching
endpoints are merged because every boundary is inclusive).

Verdicts
--------
* :attr:`Verdict.ADMIT`        -- the feasible union is non-empty and the
                                  whole union is inside the admission radius
                                  (``D <= radius``, equality included).
* :attr:`Verdict.REJECT`       -- records are mutually consistent but the
                                  whole feasible set is not contained in the
                                  radius; :attr:`RadiusRelation` tells whether
                                  the union is entirely beyond the radius or
                                  straddles it.
* :attr:`Verdict.UNDECIDABLE`  -- no wrap / scale / delay assignment satisfies
                                  all rounds: the records conflict.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from itertools import product
from typing import Iterable, Sequence

__all__ = [
    "Interval",
    "TickPair",
    "Verdict",
    "RadiusRelation",
    "DistanceReport",
    "to_fraction",
    "candidate_elapsed_ticks",
    "project_wrap_combo",
    "merge_intervals",
    "assess_nearfield",
]

RationalLike = "int | Fraction | str"


def to_fraction(value: int | Fraction | str, name: str = "value") -> Fraction:
    """Convert an integer, :class:`Fraction` or rational string to ``Fraction``.

    Strings accepted by :class:`Fraction` are supported, e.g. ``"1/3"`` or
    ``"0.5"``.  ``float`` inputs are intentionally rejected so that no binary
    approximation can enter the conservative computation.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(
                f"{name} must be an exact rational (int/Fraction/'a/b'); got {value!r}"
            ) from exc
    raise TypeError(
        f"{name} must be int, Fraction or rational string, got {type(value).__name__}"
    )


@dataclass(frozen=True)
class Interval:
    """A closed rational interval ``[low, high]`` with ``low <= high``."""

    low: Fraction
    high: Fraction

    @classmethod
    def parse(cls, low: int | Fraction | str, high: int | Fraction | str) -> "Interval":
        lo = to_fraction(low, "interval.low")
        hi = to_fraction(high, "interval.high")
        if lo > hi:
            raise ValueError(f"interval is empty: low={lo} > high={hi}")
        return cls(lo, hi)

    def contains(self, distance: Fraction) -> bool:
        return self.low <= distance <= self.high

    def __repr__(self) -> str:  # pragma: no cover - debugging convenience
        return f"Interval({self.low!r}, {self.high!r})"


@dataclass(frozen=True)
class TickPair:
    """One round's two counter readings: challenge stamp and receipt stamp."""

    challenge: int
    response: int

    @classmethod
    def coerce(cls, item: "TickPair | tuple[int, int] | list[int]") -> "TickPair":
        if isinstance(item, TickPair):
            return item
        if isinstance(item, (tuple, list)) and len(item) == 2:
            return cls(int(item[0]), int(item[1]))
        raise TypeError(
            f"round must be a TickPair or a (challenge, response) pair; got {item!r}"
        )


class Verdict(str, Enum):
    """Top-level decision of the conservative distance gate."""

    ADMIT = "admit"
    REJECT = "reject"
    UNDECIDABLE = "undecidable"


class RadiusRelation(str, Enum):
    """How the feasible union relates to the admission radius ``R``."""

    WITHIN = "within"
    """Every feasible distance satisfies ``0 <= D <= R``."""

    STRADDLE = "straddle"
    """The union contains distances at or below ``R`` and distances above ``R``."""

    BEYOND = "beyond"
    """Every feasible distance satisfies ``D > R``."""

    EMPTY = "empty"
    """The feasible union is empty (conflicting records)."""


@dataclass(frozen=True)
class DistanceReport:
    """Result of :func:`assess_nearfield`."""

    verdict: Verdict
    relation: RadiusRelation
    intervals: tuple[Interval, ...]
    """Merged maximal closed intervals of feasible distances, sorted."""

    radius: Fraction
    feasible: bool
    """Whether at least one distance assignment satisfies every round."""

    all_within_radius: bool
    """True iff the whole feasible union is contained in ``[0, radius]``."""

    min_distance: Fraction | None
    max_distance: Fraction | None
    wrap_combinations_tested: int
    wrap_combinations_feasible: int

    @property
    def admitted(self) -> bool:
        """Convenience predicate: the near-field identity is admitted."""
        return self.verdict is Verdict.ADMIT

    def distances_within_radius(self) -> tuple[Interval, ...]:
        """Return the portions of the union lying inside the radius."""
        out: list[Interval] = []
        for iv in self.intervals:
            lo = max(iv.low, Fraction(0))
            hi = min(iv.high, self.radius)
            if lo <= hi:
                out.append(Interval(lo, hi))
        return tuple(merge_intervals(out))


def candidate_elapsed_ticks(
    challenge: int,
    response: int,
    modulus: int,
    max_wraps: int,
) -> list[int]:
    """Enumerate plausible elapsed tick counts for one round.

    For wrap counts ``w = 0..max_wraps`` the candidate is
    ``response - challenge + w * modulus``; non-positive results are dropped
    (the response stamp must not precede the challenge stamp).
    """
    base = response - challenge
    return [base + w * modulus for w in range(max_wraps + 1) if base + w * modulus >= 0]


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Merge closed intervals, joining overlapping or touching ones."""
    ordered = sorted(intervals, key=lambda iv: (iv.low, iv.high))
    merged: list[Interval] = []
    for iv in ordered:
        if not merged or iv.low > merged[-1].high:
            merged.append(iv)
        else:
            if iv.high > merged[-1].high:
                merged[-1] = Interval(merged[-1].low, iv.high)
    return merged


def project_wrap_combo(
    elapsed: Sequence[int],
    *,
    tick_lo: Fraction,
    tick_hi: Fraction,
    speed: Fraction,
    delay_lo: Fraction,
    delay_hi: Fraction,
) -> Interval | None:
    """Project the joint feasible region of one wrap combination onto D.

    Parameters
    ----------
    elapsed:
        One candidate elapsed tick count per round (same wrap combination).
    tick_lo, tick_hi:
        Common closed range of tick durations (seconds per tick).
    speed:
        Propagation speed in distance units per second (``> 0``).
    delay_lo, delay_hi:
        Calibrated processing-delay interval (seconds).

    Returns the closed interval of feasible distances, or ``None`` when the
    combination is infeasible.  All arithmetic is exact.
    """
    if tick_lo <= 0 or tick_hi < tick_lo:
        raise ValueError("invalid tick range")
    if speed <= 0:
        raise ValueError("speed must be positive")
    if delay_lo < 0 or delay_hi < delay_lo:
        raise ValueError("invalid processing-delay interval")

    half_v = speed / 2  # factor from the round trip: E*s = 2D/v + p

    # Each round yields two affine boundary lines D = A*s + B:
    #   lower bound from the largest processing delay:
    #       D >= half_v*(E*s - delay_hi)
    #   upper bound from the smallest processing delay:
    #       D <= half_v*(E*s - delay_lo)
    lines: list[tuple[Fraction, Fraction]] = []
    for e in elapsed:
        a = half_v * Fraction(e)
        lines.append((a, -half_v * delay_hi))
        lines.append((a, -half_v * delay_lo))

    # Critical scale values: range endpoints, line/D=0 crossings and all
    # pairwise line intersections (envelope switches and feasibility edges).
    candidates: set[Fraction] = {tick_lo, tick_hi}
    for a, b in lines:
        if a != 0:
            candidates.add(-b / a)  # D = 0 crossing of this boundary
    for i in range(len(lines)):
        a1, b1 = lines[i]
        for j in range(i + 1, len(lines)):
            a2, b2 = lines[j]
            if a1 == a2:
                continue  # parallel (including coincident) lines: no vertex
            # a1*s + b1 == a2*s + b2  ->  s = (b2 - b1)/(a1 - a2)
            candidates.add((b2 - b1) / (a1 - a2))

    slices: list[Interval] = []
    for s in candidates:
        if s < tick_lo or s > tick_hi:
            continue
        lower: Fraction = Fraction(0)
        upper: Fraction | None = None
        for e in elapsed:
            a = half_v * Fraction(e)
            lower = max(lower, a * s - half_v * delay_hi)
            upper_line = a * s - half_v * delay_lo
            upper = upper_line if upper is None else min(upper, upper_line)
        assert upper is not None
        if lower <= upper:
            slices.append(Interval(lower, upper))

    if not slices:
        return None

    # The feasible (s, D) set is a convex polygon, so its D-projection is one
    # interval; its extrema are attained at critical scales evaluated above.
    return Interval(
        low=min(iv.low for iv in slices),
        high=max(iv.high for iv in slices),
    )


def assess_nearfield(
    rounds: Sequence[TickPair | tuple[int, int] | list[int]],
    *,
    modulus: int | Fraction | str,
    processing_delay: tuple[int | Fraction | str, int | Fraction | str],
    speed: int | Fraction | str,
    max_wraps: int,
    admission_radius: int | Fraction | str,
    tick_seconds: int | Fraction | str | None = None,
    tick_range: tuple[int | Fraction | str, int | Fraction | str] | None = None,
) -> DistanceReport:
    """Conservatively assess near-field identity from authenticated rounds.

    See the module docstring for the full model.  Returns a
    :class:`DistanceReport` whose ``intervals`` are the merged union of all
    feasible distance intervals and whose ``verdict`` is one of
    ``ADMIT`` / ``REJECT`` / ``UNDECIDABLE``.

    Exactly one of ``tick_seconds`` (a single exact common scale) or
    ``tick_range`` (a common closed scale range ``(lo, hi)`` in seconds per
    tick) must be supplied.
    """
    # ---- parse and validate session parameters (all exact) ----
    modulus_value = to_fraction(modulus, "modulus")
    if modulus_value.denominator != 1 or modulus_value <= 0:
        raise ValueError("modulus must be a positive integer")
    m = int(modulus_value)

    if isinstance(max_wraps, bool) or not isinstance(max_wraps, int) or max_wraps < 0:
        raise ValueError("max_wraps must be a non-negative integer")
    wraps_bound = max_wraps

    v = to_fraction(speed, "speed")
    if v <= 0:
        raise ValueError("speed must be strictly positive")

    delay_lo = to_fraction(processing_delay[0], "processing_delay[0]")
    delay_hi = to_fraction(processing_delay[1], "processing_delay[1]")
    if delay_lo < 0 or delay_lo > delay_hi:
        raise ValueError("processing_delay must satisfy 0 <= lo <= hi")

    radius = to_fraction(admission_radius, "admission_radius")
    if radius < 0:
        raise ValueError("admission_radius must be non-negative")

    if tick_seconds is not None and tick_range is not None:
        raise ValueError("specify either tick_seconds or tick_range, not both")
    if tick_seconds is not None:
        scale = to_fraction(tick_seconds, "tick_seconds")
        if scale <= 0:
            raise ValueError("tick_seconds must be strictly positive")
        tick_lo = tick_hi = scale
    elif tick_range is not None:
        tick_lo = to_fraction(tick_range[0], "tick_range[0]")
        tick_hi = to_fraction(tick_range[1], "tick_range[1]")
        if tick_lo <= 0 or tick_lo > tick_hi:
            raise ValueError("tick_range must satisfy 0 < lo <= hi")
    else:
        raise ValueError("one of tick_seconds or tick_range must be provided")

    if not rounds:
        raise ValueError("at least one challenge/response round is required")
    pairs = [TickPair.coerce(r) for r in rounds]
    for pair in pairs:
        if not (0 <= pair.challenge < m and 0 <= pair.response < m):
            raise ValueError(
                f"counter readings must be residues in [0, {m - 1}]; got {pair!r}"
            )

    # ---- enumerate per-round wrap candidates and joint combinations ----
    candidate_lists = [
        candidate_elapsed_ticks(p.challenge, p.response, m, wraps_bound)
        for p in pairs
    ]

    combinations_tested = 0
    combo_intervals: list[Interval] = []
    for combo in product(*candidate_lists):
        combinations_tested += 1
        interval = project_wrap_combo(
            combo,
            tick_lo=tick_lo,
            tick_hi=tick_hi,
            speed=v,
            delay_lo=delay_lo,
            delay_hi=delay_hi,
        )
        if interval is not None:
            combo_intervals.append(interval)

    union = tuple(merge_intervals(combo_intervals))

    # ---- verdict ----
    if not union:
        return DistanceReport(
            verdict=Verdict.UNDECIDABLE,
            relation=RadiusRelation.EMPTY,
            intervals=(),
            radius=radius,
            feasible=False,
            all_within_radius=False,
            min_distance=None,
            max_distance=None,
            wrap_combinations_tested=combinations_tested,
            wrap_combinations_feasible=len(combo_intervals),
        )

    d_min = min(iv.low for iv in union)
    d_max = max(iv.high for iv in union)
    all_within = d_max <= radius  # lows are clipped to >= 0 by the model

    if all_within:
        verdict = Verdict.ADMIT
        relation = RadiusRelation.WITHIN
    elif d_min > radius:
        verdict = Verdict.REJECT
        relation = RadiusRelation.BEYOND
    else:
        verdict = Verdict.REJECT
        relation = RadiusRelation.STRADDLE

    return DistanceReport(
        verdict=verdict,
        relation=relation,
        intervals=union,
        radius=radius,
        feasible=True,
        all_within_radius=all_within,
        min_distance=d_min,
        max_distance=d_max,
        wrap_combinations_tested=combinations_tested,
        wrap_combinations_feasible=len(combo_intervals),
    )
