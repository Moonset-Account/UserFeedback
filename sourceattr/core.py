"""Source-attribution of a variable-rate archived copy against an integer band.

The module works entirely with exact :class:`~fractions.Fraction` arithmetic;
floating point values are deliberately rejected so that fractional phases and
rational step sizes never accumulate rounding error.

Replay model
------------

Let ``x[0..N-1]`` be the original integer band and let ``y[0..M-1]`` be the
archived copy.  The copy is produced by walking the band at variable rate:

* ``t[0]`` is the *starting phase* drawn from a finite, caller-supplied set of
  rational candidates;
* the copy indices are partitioned into constant-step segments by the marked
  boundaries; segment ``j`` owns a single step ``s[j]`` chosen from the
  allowed rational step set;
* the walk obeys the exact invariant

      t[0]   = starting phase
      t[k+1] = t[k] + s(owner(k + 1))

  i.e. the step of the segment owning the *arriving* sample moves the walk
  from ``k`` to ``k+1``.  At a boundary the device switches to the new
  segment's step before producing that segment's first sample, while the
  accumulated fractional phase carries over unchanged; inside one segment the
  step is constant;
* the value at position ``t`` is the linear interpolation of the two
  neighbouring original samples (or the exact sample when ``t`` is integral),
  rounded to an integer with the requested rule.

:func:`attribute` enumerates every ``(starting phase, piecewise steps)``
combination that replays the copy sample-for-sample and reports, for each
disputed copy index, the original-band interval each explanation cites.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Sequence

from .rounding import ROUND_HALF_EVEN, ROUNDERS, round_value

__all__ = [
    "AttributionError",
    "AttributionResult",
    "DisputedReference",
    "Explanation",
    "ambiguous_pair",
    "attribute",
    "positions",
    "replay",
]


class AttributionError(ValueError):
    """Raised when an input cannot describe a valid attribution problem."""


class _OutOfBand(Exception):
    """Internal sentinel: a rational position does not intersect the band."""


# --------------------------------------------------------------------------- #
# Input helpers
# --------------------------------------------------------------------------- #
def _as_fraction(value, what: str) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise AttributionError(f"{what} must be rational, got bool")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError):
            raise AttributionError(
                f"{what} is not a valid rational number: {value!r}"
            ) from None
    if isinstance(value, tuple) and len(value) == 2:
        numerator = _as_fraction(value[0], f"{what} numerator")
        denominator = _as_fraction(value[1], f"{what} denominator")
        if denominator == 0:
            raise AttributionError(f"{what} has zero denominator")
        return numerator / denominator
    raise AttributionError(
        f"{what} must be a Fraction, int, rational string or (num, den) "
        f"tuple, got {type(value).__name__}"
    )


def _rational_list(values, what: str, *, positive: bool) -> list[Fraction]:
    if not isinstance(values, (list, tuple)):
        raise AttributionError(f"{what} must be a list or tuple")
    if len(values) == 0:
        raise AttributionError(f"{what} must not be empty")
    out: list[Fraction] = []
    for raw in values:
        frac = _as_fraction(raw, what)
        if positive and frac <= 0:
            raise AttributionError(f"{what} entries must be positive, got {raw!r}")
        if not positive and frac < 0:
            raise AttributionError(
                f"{what} entries must be non-negative, got {raw!r}"
            )
        if frac not in out:
            out.append(frac)
    return out


def _check_band(band: Sequence[int], what: str) -> list[int]:
    if not isinstance(band, (list, tuple)):
        raise AttributionError(f"{what} must be a list or tuple of integers")
    if len(band) < 2:
        raise AttributionError(f"{what} must contain at least two samples")
    out = []
    for v in band:
        if isinstance(v, bool) or not isinstance(v, int):
            raise AttributionError(f"{what} entries must be integers")
        out.append(v)
    return out


def _check_boundaries(boundaries, copy_len: int) -> list[int]:
    if not isinstance(boundaries, (list, tuple)):
        raise AttributionError("segment_boundaries must be a list or tuple")
    prev = 0
    out: list[int] = []
    for b in boundaries:
        if isinstance(b, bool) or not isinstance(b, int):
            raise AttributionError("segment boundaries must be integers")
        if b <= prev:
            raise AttributionError(
                "segment boundaries must be strictly increasing indices"
            )
        if b >= copy_len:
            raise AttributionError(
                f"segment boundary {b} is outside the copy (length {copy_len})"
            )
        out.append(b)
        prev = b
    return out


def _segments(copy_len: int, boundaries: Sequence[int]):
    """Yield ``(start, end, segment_index)`` half-open index ranges."""
    start = 0
    for seg_index, boundary in enumerate(boundaries):
        yield start, boundary, seg_index
        start = boundary
    yield start, copy_len, len(boundaries)


# --------------------------------------------------------------------------- #
# Exact sampling
# --------------------------------------------------------------------------- #
def _interp(band: Sequence[int], t: Fraction) -> Fraction:
    """Linear interpolation of ``band`` at exact rational position ``t``."""
    # math.floor works for negative rationals too; numerator // denominator
    # alone would silently mis-index anything below zero.
    i = math.floor(t)
    frac = t - i
    if frac == 0:
        return Fraction(band[i])
    return Fraction(band[i]) + frac * (band[i + 1] - band[i])


def _sample_at(
    band: Sequence[int], t: Fraction, rounding: str
) -> int:
    if t < 0 or t > len(band) - 1:
        raise _OutOfBand(t)
    return round_value(_interp(band, t), rounding)


def positions(
    start_phase: Fraction, steps: Sequence[Fraction], count: int
) -> list[Fraction]:
    """Return the ``count`` exact rational positions a replay walks through.

    ``steps[k-1]`` is the step that *arrives at* sample ``k`` from sample
    ``k-1`` (the step of the segment owning sample ``k``), so ``steps`` holds
    ``count - 1`` entries and satisfies ``t[k] = t[k-1] + steps[k-1]``.
    Segment boundaries are not needed here because a concrete arriving step per
    output index has already been resolved by :func:`attribute`.
    """
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise AttributionError("count must be a non-negative integer")
    if count == 0:
        return []
    if len(steps) < count - 1:
        raise AttributionError(
            f"need at least {count - 1} steps for {count} samples, "
            f"got {len(steps)}"
        )
    out = [Fraction(start_phase)]
    t = Fraction(start_phase)
    for k in range(1, count):
        t = t + steps[k - 1]
        out.append(t)
    return out


def replay(
    band: Sequence[int],
    start_phase,
    steps: Sequence,
    *,
    count: int | None = None,
    rounding: str = ROUND_HALF_EVEN,
) -> list[int]:
    """Replay an archived copy from a starting phase and a step per sample.

    ``steps[k]`` is the step used to arrive at sample ``k+1`` (the constant
    step of the segment owning sample ``k+1``), so ``steps`` contains
    ``count - 1`` entries and the walk obeys ``t[k+1] = t[k] + steps[k]``.
    At a boundary the new segment's step first applies to that segment's
    first sample while the fractional phase carries over.  Raises
    :class:`AttributionError` if a position leaves the original band.
    """
    checked_band = _check_band(band, "band")
    phase = _as_fraction(start_phase, "start_phase")
    if phase < 0:
        raise AttributionError("start_phase must be non-negative")
    step_list = [_as_fraction(s, "steps") for s in steps]
    for s in step_list:
        if s <= 0:
            raise AttributionError("steps entries must be positive")
    if count is None:
        count = len(step_list) + 1
    if count < 1:
        raise AttributionError("count must be at least one sample")
    if len(step_list) < count - 1:
        raise AttributionError(
            f"need at least {count - 1} steps for {count} samples, "
            f"got {len(step_list)}"
        )

    t = phase
    out: list[int] = []
    for k in range(count):
        try:
            out.append(_sample_at(checked_band, t, rounding))
        except _OutOfBand:
            raise AttributionError(
                f"position {t} at copy index {k} is outside the original "
                f"band [0, {len(checked_band) - 1}]"
            ) from None
        if k + 1 < count:
            t = t + step_list[k]
    return out


# --------------------------------------------------------------------------- #
# Result types
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Explanation:
    """One fully consistent replay of the archived copy."""

    start_phase: Fraction
    steps: tuple[Fraction, ...]
    positions: tuple[Fraction, ...]

    def replay(self, band: Sequence[int], rounding: str = ROUND_HALF_EVEN):
        """Re-synthesise the copy from this explanation."""
        return replay(
            band,
            self.start_phase,
            list(self.steps),
            count=len(self.positions),
            rounding=rounding,
        )


@dataclass(frozen=True)
class DisputedReference:
    """Original-band interval citations for one disputed copy index."""

    copy_index: int
    intervals: tuple[tuple[Fraction, Fraction], ...]
    union: tuple[Fraction, Fraction]

    def integer_citation(self) -> int | None:
        """The cited original index when every explanation lands on it."""
        lo, hi = self.union
        if lo == hi and lo.denominator == 1:
            return int(lo)
        return None


@dataclass(frozen=True)
class AttributionResult:
    """Outcome of :func:`attribute`."""

    explanations: tuple[Explanation, ...]
    disputed: tuple[DisputedReference, ...]
    rounding: str
    band_length: int
    copy_length: int

    @property
    def is_ambiguous(self) -> bool:
        return len(self.explanations) > 1

    def replay_explanations(
        self, band: Sequence[int]
    ) -> tuple[list[int], ...]:
        return tuple(e.replay(band, self.rounding) for e in self.explanations)


def _reference_interval(t: Fraction) -> tuple[Fraction, Fraction]:
    i = math.floor(t)
    if t.denominator == 1:
        return t, t
    return Fraction(i), Fraction(i + 1)


def _merge(intervals: Iterable[tuple[Fraction, Fraction]]):
    ordered = sorted(intervals)
    merged: list[list[Fraction]] = []
    for lo, hi in ordered:
        if not merged or lo > merged[-1][1]:
            merged.append([lo, hi])
        elif hi > merged[-1][1]:
            merged[-1][1] = hi
    return tuple((lo, hi) for lo, hi in merged)


# --------------------------------------------------------------------------- #
# Exhaustive attribution search
# --------------------------------------------------------------------------- #
def attribute(
    band: Sequence[int],
    copy: Sequence[int],
    *,
    start_phases: Sequence,
    allowed_steps: Sequence,
    segment_boundaries: Sequence[int] = (),
    rounding: str = ROUND_HALF_EVEN,
    disputed_indices: Sequence[int] | None = None,
) -> AttributionResult:
    """Enumerate every replay consistent with the archived copy.

    Parameters
    ----------
    band:
        Original integer samples ``x[0..N-1]``.
    copy:
        Archived integer samples ``y[0..M-1]``.
    start_phases:
        Finite, non-empty set of rational starting-phase candidates.
    allowed_steps:
        Non-empty set of positive rational step sizes; the export device may
        only pick a step from this set.
    segment_boundaries:
        Copy indices where the step may change.  The step is constant on
        ``[boundary[k], boundary[k+1])`` and may differ between adjacent
        segments; the accumulated fractional phase carries across boundaries.
    rounding:
        One of the rules supported by :mod:`sourceattr.rounding`.
    disputed_indices:
        Copy indices whose original-band citations must be reported.  Defaults
        to every index whose citation differs between explanations.
    """
    checked_band = _check_band(band, "band")
    if not isinstance(copy, (list, tuple)) or len(copy) < 1:
        raise AttributionError("copy must be a non-empty list/tuple of integers")
    checked_copy = []
    for v in copy:
        if isinstance(v, bool) or not isinstance(v, int):
            raise AttributionError("copy entries must be integers")
        checked_copy.append(v)
    phases = _rational_list(start_phases, "start_phases", positive=False)
    steps = _rational_list(allowed_steps, "allowed_steps", positive=True)
    boundaries = _check_boundaries(segment_boundaries, len(checked_copy))
    if rounding not in ROUNDERS:
        raise AttributionError(f"unknown rounding rule {rounding!r}")

    n_band = len(checked_band)
    m_copy = len(checked_copy)
    segment_ranges = list(_segments(m_copy, boundaries))
    segment_count = len(segment_ranges)
    last_index = n_band - 1

    found: list[tuple[Fraction, tuple[Fraction, ...], tuple[Fraction, ...]]] = []
    seen: set[tuple[Fraction, tuple[Fraction, ...]]] = set()

    # Canonical replay invariant (identical in replay(), positions() and here):
    #
    #   t[0]   = starting phase
    #   t[k+1] = t[k] + s(owner(k + 1))
    #
    # The step of the segment owning the *arriving* sample moves the walk from
    # k to k+1.  At a marked boundary the device switches to the new segment's
    # step before producing that segment's first sample; the accumulated
    # fractional phase carries over unchanged.  Inside one segment the step is
    # constant, so the choice is made at each segment's first sample and
    # locked until the next boundary.
    owner = [0] * m_copy
    for start, end, seg_idx in segment_ranges:
        for k in range(start, end):
            owner[k] = seg_idx

    def dfs(
        k: int,
        t: Fraction,
        per_sample_steps: list[Fraction],
        walked: list[Fraction],
        locked_step: Fraction | None,
    ) -> None:
        if k == m_copy:
            key = (walked[0], tuple(per_sample_steps))
            if key not in seen:
                seen.add(key)
                found.append((walked[0], tuple(per_sample_steps), tuple(walked)))
            return

        if t < 0 or t > last_index:
            return
        try:
            produced = _sample_at(checked_band, t, rounding)
        except _OutOfBand:
            return
        if produced != checked_copy[k]:
            return
        walked = walked + [t]

        if k + 1 == m_copy:
            dfs(k + 1, t, per_sample_steps, walked, locked_step)
            return

        # The step arriving at k+1 is s(owner(k+1)); pick freely when k+1
        # opens a new segment (or for the very first advance of a single
        # segment problem), otherwise reuse the locked segment step.
        opens_new_segment = (
            locked_step is None or owner[k + 1] != owner[k]
        )
        choices = steps if opens_new_segment else (locked_step,)
        for s in choices:
            dfs(
                k + 1,
                t + s,
                per_sample_steps + [s],
                walked,
                s,
            )

    for phase in phases:
        dfs(0, phase, [], [], None)

    explanations = tuple(
        Explanation(start_phase=ph, steps=st, positions=pos)
        for ph, st, pos in found
    )

    # ------------------------------------------------------------------ #
    # Disputed citations
    # ------------------------------------------------------------------ #
    if disputed_indices is None:
        candidate_indices = set()
        if len(explanations) > 1:
            for k in range(m_copy):
                intervals = {
                    _reference_interval(e.positions[k]) for e in explanations
                }
                if len(intervals) > 1:
                    candidate_indices.add(k)
        chosen = sorted(candidate_indices)
    else:
        chosen = []
        for idx in disputed_indices:
            if isinstance(idx, bool) or not isinstance(idx, int):
                raise AttributionError("disputed indices must be integers")
            if not 0 <= idx < m_copy:
                raise AttributionError(
                    f"disputed index {idx} is outside the copy "
                    f"(length {m_copy})"
                )
            chosen.append(idx)

    disputed: list[DisputedReference] = []
    for k in chosen:
        if not explanations:
            raise AttributionError(
                f"cannot cite copy index {k}: no replay is consistent with "
                f"the archived copy"
            )
        intervals = tuple(
            _reference_interval(e.positions[k]) for e in explanations
        )
        union = _merge(intervals)
        merged = union[0] if len(union) == 1 else (union[0][0], union[-1][1])
        disputed.append(
            DisputedReference(copy_index=k, intervals=intervals, union=merged)
        )

    return AttributionResult(
        explanations=explanations,
        disputed=tuple(disputed),
        rounding=rounding,
        band_length=n_band,
        copy_length=m_copy,
    )


def ambiguous_pair(result: AttributionResult) -> tuple[Explanation, Explanation]:
    """Return two distinct explanations when a replay is ambiguous.

    Both explanations individually re-synthesise the exact same copy, which is
    the ambiguity guarantee required when the waveform repeats.
    """
    if len(result.explanations) < 2:
        raise AttributionError(
            f"need at least two explanations, found {len(result.explanations)}"
        )
    return result.explanations[0], result.explanations[1]
