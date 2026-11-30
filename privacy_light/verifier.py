"""Acceptance verification over all feasible integer delay assignments.

A single acceptance run fixes one integer delay per component and reuses it on
every edge of that component.  The checker enumerates the Cartesian product of
all delay intervals and replays the full synthetic signal chain for each
assignment.  The acceptance rule passes only when *every* feasible assignment
keeps the effective privacy light lit across every real sampling segment and
its lead/tail margins.

A separate conservative analysis deliberately ignores cross-edge correlation
(it intersects the independently computed worst case of every edge), which can
report false gaps that the exhaustive enumeration proves unreachable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from typing import Dict, List, Sequence, Tuple

from .intervals import (
    merge_intervals,
    intersect_interval_sets,
    subtract_interval_sets,
    IntervalSet,
)
from .signals import (
    Edge,
    edges_to_intervals,
    debounce_edges,
    apply_hold,
    effective_light_intervals,
    simulate,
    SimulationResult,
)

# Canonical component order; also defines deterministic enumeration order.
COMPONENTS = ("power", "capture", "primary", "backup", "debounce", "hold")


@dataclass(frozen=True)
class DelayInterval:
    """Inclusive integer delay interval ``[low, high]``."""

    low: int
    high: int

    def __post_init__(self) -> None:
        if not isinstance(self.low, int) or not isinstance(self.high, int):
            raise ValueError("delay bounds must be integers")
        if isinstance(self.low, bool) or isinstance(self.high, bool):
            raise ValueError("delay bounds must be plain integers, not booleans")
        if self.low < 0 or self.high < 0:
            raise ValueError("delay bounds must be non-negative")
        if self.low > self.high:
            raise ValueError("delay interval low bound must not exceed high bound")

    def values(self) -> range:
        return range(self.low, self.high + 1)


@dataclass(frozen=True)
class AcceptanceSpec:
    """All inputs for one acceptance review."""

    power_edges: Sequence[Edge]
    capture_edges: Sequence[Edge]
    primary_edges: Sequence[Edge]
    backup_edges: Sequence[Edge]
    power_delay: DelayInterval
    capture_delay: DelayInterval
    primary_delay: DelayInterval
    backup_delay: DelayInterval
    debounce: DelayInterval
    hold: DelayInterval
    lead_margin: int
    tail_margin: int
    max_assignments: int = 100_000

    def intervals(self) -> Dict[str, DelayInterval]:
        return {
            "power": self.power_delay,
            "capture": self.capture_delay,
            "primary": self.primary_delay,
            "backup": self.backup_delay,
            "debounce": self.debounce,
            "hold": self.hold,
        }


@dataclass(frozen=True)
class Violation:
    """Shortest replayable dark interval found across all assignments."""

    interval: Tuple[int, int]
    length: int
    assignment: Dict[str, int]
    replay: SimulationResult


@dataclass(frozen=True)
class VerificationResult:
    accepted: bool
    total_assignments: int
    clean_assignments: int
    shortest_violation: Violation | None
    conservative_dark_gaps: IntervalSet
    conservative_false_gap: bool
    max_assignments: int = 100_000
    replays: List[SimulationResult] = field(default_factory=list)


def validate_trajectory(edges: Sequence[Edge], name: str, allow_empty: bool = False) -> None:
    """Validate a closed binary edge trajectory.

    Edges must be ``(time, value)`` pairs with strictly increasing non-negative
    integer times, alternating values starting with 1, and ending back at 0.
    """
    if not edges:
        if allow_empty:
            return
        raise ValueError(f"{name} trajectory must not be empty")
    state = 0
    last_t = -1
    for t, v in edges:
        if not isinstance(t, int) or isinstance(t, bool):
            raise ValueError(f"{name}: edge times must be plain integers")
        if not isinstance(v, int) or isinstance(v, bool) or v not in (0, 1):
            raise ValueError(f"{name}: edge values must be 0 or 1")
        if t < 0:
            raise ValueError(f"{name}: edge times must be non-negative")
        if t <= last_t:
            raise ValueError(f"{name}: edge times must be strictly increasing")
        if v == state:
            raise ValueError(f"{name}: consecutive edges must toggle the state")
        state = v
        last_t = t
    if state != 0:
        raise ValueError(f"{name}: trajectory must end in state 0 (closed pulse train)")


def check_ordering(power_edges: Sequence[Edge], capture_edges: Sequence[Edge]) -> None:
    """Enforce request-level precedence.

    Capture may switch on only while the power domain is requested on, and the
    power domain may switch off only after capture has been requested off.
    """
    validate_trajectory(power_edges, "power")
    validate_trajectory(capture_edges, "capture")
    events = sorted(
        [(t, "power", v) for t, v in power_edges]
        + [(t, "capture", v) for t, v in capture_edges],
        key=lambda e: (e[0], 0 if e[1] == "power" else 1),
    )
    power_state = 0
    capture_state = 0
    for _, kind, value in events:
        if kind == "capture":
            if value == 1 and power_state == 0:
                raise ValueError("ordering violation: capture-on requested while power is off")
            capture_state = value
        else:
            if value == 0 and capture_state == 1:
                raise ValueError("ordering violation: power-off requested while capture is on")
            power_state = value


def enumerate_assignments(spec: AcceptanceSpec) -> List[Dict[str, int]]:
    """Enumerate every feasible fixed-delay assignment in canonical order."""
    intervals = spec.intervals()
    sizes = [len(intervals[name].values()) for name in COMPONENTS]
    total = 1
    for size in sizes:
        total *= size
    if total > spec.max_assignments:
        raise ValueError(
            f"feasible assignment count {total} exceeds max_assignments "
            f"{spec.max_assignments}; narrow the delay intervals or raise the cap"
        )
    out: List[Dict[str, int]] = []
    for combo in product(*(intervals[name].values() for name in COMPONENTS)):
        out.append(dict(zip(COMPONENTS, combo)))
    return out


def _guaranteed_on_from_switches(
    edges: Sequence[Edge], delay_interval: DelayInterval
) -> IntervalSet:
    """Worst-case guaranteed on-intervals with per-edge independent delays.

    Each edge is shifted independently: on-edges use the interval high bound
    (latest possible turn-on) and off-edges use the low bound (earliest
    possible turn-off).  This deliberately discards the rule that one run uses
    a single fixed delay per component across all edges, so it is a sound
    conservative envelope that can contain false gaps.
    """
    worst_edges: List[Edge] = []
    for t, v in edges:
        shift = delay_interval.high if v == 1 else delay_interval.low
        worst_edges.append((t + shift, v))
    return edges_to_intervals(worst_edges)


def _conservative_light_path(
    edges: Sequence[Edge], delay_interval: DelayInterval, debounce_low: int, hold_low: int
) -> IntervalSet:
    """Conservative per-path lit intervals using per-edge independent delays."""
    worst_edges: List[Edge] = []
    for t, v in edges:
        shift = delay_interval.high if v == 1 else delay_interval.low
        worst_edges.append((t + shift, v))
    filtered = debounce_edges(worst_edges, debounce_low)
    lit = edges_to_intervals(filtered)
    return apply_hold(lit, hold_low)


def conservative_gap_analysis(spec: AcceptanceSpec) -> IntervalSet:
    """Conservative dark-gap estimate ignoring per-run edge correlation."""
    guaranteed_power = _guaranteed_on_from_switches(spec.power_edges, spec.power_delay)
    guaranteed_capture = _guaranteed_on_from_switches(spec.capture_edges, spec.capture_delay)
    guaranteed_sampling = intersect_interval_sets(guaranteed_power, guaranteed_capture)

    # Each light path is bounded independently; the effective light is the
    # brighter-wins union of the two conservative envelopes.
    guaranteed_primary = _conservative_light_path(
        spec.primary_edges, spec.primary_delay, spec.debounce.low, spec.hold.low
    )
    guaranteed_backup = _conservative_light_path(
        spec.backup_edges, spec.backup_delay, spec.debounce.low, spec.hold.low
    )
    guaranteed_light = effective_light_intervals(guaranteed_primary, guaranteed_backup)

    required: IntervalSet = []
    for start, end in guaranteed_sampling:
        required.append((start - spec.lead_margin, end + spec.tail_margin))
    required = merge_intervals(required)
    return subtract_interval_sets(required, guaranteed_light)


def verify(spec: AcceptanceSpec) -> VerificationResult:
    """Enumerate all feasible assignments and verify the acceptance rule."""
    for name, edges in (
        ("power", spec.power_edges),
        ("capture", spec.capture_edges),
        ("primary", spec.primary_edges),
        ("backup", spec.backup_edges),
    ):
        validate_trajectory(edges, name, allow_empty=(name == "backup"))
    check_ordering(spec.power_edges, spec.capture_edges)
    if spec.lead_margin < 0 or spec.tail_margin < 0:
        raise ValueError("margins must be non-negative")

    assignments = enumerate_assignments(spec)
    replays: List[SimulationResult] = []
    clean = 0
    best: Violation | None = None
    for assignment in assignments:
        result = simulate(
            spec.power_edges,
            spec.capture_edges,
            spec.primary_edges,
            spec.backup_edges,
            assignment,
            debounce=assignment["debounce"],
            hold=assignment["hold"],
            lead_margin=spec.lead_margin,
            tail_margin=spec.tail_margin,
        )
        replays.append(result)
        if not result.violations:
            clean += 1
            continue
        for interval in result.dark_intervals:
            candidate = Violation(
                interval=interval,
                length=interval[1] - interval[0],
                assignment=dict(assignment),
                replay=result,
            )
            if best is None or _violation_key(candidate) < _violation_key(best):
                best = candidate

    conservative_gaps = conservative_gap_analysis(spec)
    accepted = best is None
    false_gap = bool(conservative_gaps) and accepted
    return VerificationResult(
        accepted=accepted,
        total_assignments=len(assignments),
        clean_assignments=clean,
        shortest_violation=best,
        conservative_dark_gaps=conservative_gaps,
        conservative_false_gap=false_gap,
        max_assignments=spec.max_assignments,
        replays=replays,
    )


def _violation_key(v: Violation) -> Tuple[int, int, int, Tuple[int, ...]]:
    # Shortest interval first; ties resolved by position, then canonical
    # assignment order so results are fully deterministic.
    return (
        v.length,
        v.interval[0],
        v.interval[1],
        tuple(v.assignment[name] for name in COMPONENTS),
    )
