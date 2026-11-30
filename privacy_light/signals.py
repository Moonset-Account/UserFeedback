"""Synthetic hardware signal chain.

Trajectory edges are ``(time, value)`` pairs where ``value`` is 0 or 1 and the
implicit state before the first edge is 0.  The chain for one light path is::

    request edges -> fixed per-component edge delay -> debounce -> brightness hold

Debounce semantics (threshold ``k``):

* a state change only takes effect after the source stays in the new state for
  at least ``k`` time units;
* a pulse strictly shorter than ``k`` is revoked entirely (no edge emitted);
* an opposite edge arriving before the pending change matures cancels the
  pending change.

Brightness hold extends every lit interval by ``hold`` time units; overlapping
extensions merge, which gives retriggerable hold behavior.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

from .intervals import (
    merge_intervals,
    intersect_interval_sets,
    subtract_interval_sets,
    IntervalSet,
)

Edge = Tuple[int, int]


def delay_edges(edges: Sequence[Edge], delay: int) -> List[Edge]:
    """Shift every edge by a fixed integer delay (the same delay for all edges)."""
    if delay < 0:
        raise ValueError("delay must be non-negative")
    return [(t + delay, v) for t, v in edges]


def debounce_edges(edges: Sequence[Edge], threshold: int) -> List[Edge]:
    """Apply a stability debounce filter to a binary edge list.

    The input must be well formed: alternating 0/1 values starting at 1, with
    strictly increasing non-negative timestamps.  The output keeps the same
    shape (alternating edges starting with 1) with revoked pulses removed.
    """
    if threshold < 0:
        raise ValueError("debounce threshold must be non-negative")
    out: List[Edge] = []
    last_pending: Edge | None = None  # edge waiting to mature
    last_source_t = 0
    # Source state before first edge is 0; the first emitted edge must be 0->1.
    for t, v in edges:
        if t < last_source_t:
            raise ValueError("edge timestamps must be non-decreasing")
        if last_pending is not None and t - last_pending[0] >= threshold:
            # Pending change survives: emit it before processing this edge.
            out.append((last_pending[0] + threshold, last_pending[1]))
            last_pending = None
        if last_pending is not None:
            # Opposite edge arrived before maturity: revoke the pulse.
            last_pending = None
        else:
            # No pending change: this edge starts a new waiting period.
            last_pending = (t, v)
        last_source_t = t
    if last_pending is not None:
        out.append((last_pending[0] + threshold, last_pending[1]))
    return out


def edges_to_intervals(edges: Sequence[Edge]) -> IntervalSet:
    """Convert a closed 0/1 edge trajectory into lit ``[start, end)`` intervals."""
    intervals: IntervalSet = []
    on_time: int | None = None
    state = 0
    last_t = 0
    for t, v in edges:
        if t < last_t or v not in (0, 1):
            raise ValueError("malformed edge trajectory")
        if state == 0 and v == 1:
            on_time = t
        elif state == 1 and v == 0:
            if on_time is None:
                raise ValueError("malformed edge trajectory: off edge without on edge")
            intervals.append((on_time, t))
            on_time = None
        elif v == state:
            raise ValueError("consecutive edges must toggle the state")
        state = v
        last_t = t
    if state != 0 or on_time is not None:
        raise ValueError("edge trajectory must end in state 0 (closed pulse train)")
    return merge_intervals(intervals)


def apply_hold(intervals: Sequence[Tuple[int, int]], hold: int) -> IntervalSet:
    """Extend every lit interval by ``hold`` time units and merge overlaps."""
    if hold < 0:
        raise ValueError("hold must be non-negative")
    return merge_intervals([(s, e + hold) for s, e in intervals])


def signal_path_intervals(
    request_edges: Sequence[Edge], delay: int, debounce: int, hold: int
) -> IntervalSet:
    """Full per-path chain: delay -> debounce -> intervals -> hold."""
    delayed = delay_edges(request_edges, delay)
    filtered = debounce_edges(delayed, debounce)
    lit = edges_to_intervals(filtered)
    return apply_hold(lit, hold)


def effective_light_intervals(
    primary: Sequence[Tuple[int, int]], backup: Sequence[Tuple[int, int]]
) -> IntervalSet:
    """Combine two light paths: the brighter one wins (union for 0/1 levels)."""
    return merge_intervals(list(primary) + list(backup))


def real_sampling_intervals(
    power: Sequence[Tuple[int, int]], capture: Sequence[Tuple[int, int]]
) -> IntervalSet:
    """Real sampling exists only while the power domain and capture are both on."""
    return intersect_interval_sets(power, capture)


def light_value_at(intervals: Sequence[Tuple[int, int]], t: int) -> int:
    """Point query of a merged interval set at integer time ``t``."""
    for start, end in intervals:
        if start <= t < end:
            return 1
        if start > t:
            break
    return 0


@dataclass(frozen=True)
class SimulationResult:
    """Result of replaying one concrete fixed-delay assignment."""

    assignment: Dict[str, int]
    power_intervals: IntervalSet
    capture_intervals: IntervalSet
    primary_intervals: IntervalSet
    backup_intervals: IntervalSet
    light_intervals: IntervalSet
    sampling_intervals: IntervalSet
    dark_intervals: IntervalSet
    required_windows: IntervalSet
    violations: IntervalSet


def _power_capture_intervals(
    power_edges: Sequence[Edge],
    capture_edges: Sequence[Edge],
    assignment: Dict[str, int],
) -> tuple[IntervalSet, IntervalSet]:
    power_on = edges_to_intervals(delay_edges(power_edges, assignment["power"]))
    capture_on = edges_to_intervals(delay_edges(capture_edges, assignment["capture"]))
    return power_on, capture_on


def simulate(
    power_edges: Sequence[Edge],
    capture_edges: Sequence[Edge],
    primary_edges: Sequence[Edge],
    backup_edges: Sequence[Edge],
    assignment: Dict[str, int],
    debounce: int,
    hold: int,
    lead_margin: int,
    tail_margin: int,
) -> SimulationResult:
    """Replay a complete trajectory with one concrete delay per component.

    ``assignment`` maps component names (``power``, ``capture``, ``primary``,
    ``backup``) to the single fixed delay used on every edge of that component.
    """
    power_on, capture_on = _power_capture_intervals(power_edges, capture_edges, assignment)
    primary_on = signal_path_intervals(
        primary_edges, assignment["primary"], debounce, hold
    )
    backup_on = signal_path_intervals(
        backup_edges, assignment["backup"], debounce, hold
    )
    light_on = effective_light_intervals(primary_on, backup_on)
    sampling = real_sampling_intervals(power_on, capture_on)

    required: IntervalSet = []
    for start, end in sampling:
        required.append((start - lead_margin, end + tail_margin))
    required = merge_intervals(required)

    dark = subtract_interval_sets(required, light_on)
    violations = [iv for iv in dark]
    return SimulationResult(
        assignment=dict(assignment),
        power_intervals=power_on,
        capture_intervals=capture_on,
        primary_intervals=primary_on,
        backup_intervals=backup_on,
        light_intervals=light_on,
        sampling_intervals=sampling,
        dark_intervals=dark,
        required_windows=required,
        violations=violations,
    )
