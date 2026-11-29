"""Replay a residency plan against its trace and audit the outcome.

The replay applies each planned step's evictions and fetches to a
simulated memory, observes every read (the version identifier actually
served), tracks the peak resident bytes, and cross-checks the plan's
internal consistency and the capacity bound.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Sequence, Tuple

from .planner import READ, Event, Plan


@dataclass(frozen=True)
class ReadObservation:
    """What a replayed read actually observed."""

    index: int                 # position in the event trace
    version: int               # version identifier served to the reader
    resident_bytes_after: int  # memory footprint right after the read


@dataclass(frozen=True)
class ReplayReport:
    """Audit of one replayed plan."""

    reads: Tuple[ReadObservation, ...]
    peak_resident_bytes: int
    total_transfer_cost: int
    consistent: bool          # plan steps match trace and simulated memory
    capacity_respected: bool  # no step exceeds the plan's capacity


def replay_plan(
    events: Sequence[Event],
    plan: Plan,
    sizes: Dict[int, int],
    costs: Dict[int, int],
) -> ReplayReport:
    """Execute ``plan`` step by step over ``events`` and audit it.

    Raises ``ValueError`` if the plan is infeasible or its length does
    not match the trace.  All other mismatches are reported through the
    returned :class:`ReplayReport` flags.
    """
    events = list(events)
    if not plan.feasible:
        raise ValueError("cannot replay an infeasible plan")
    if len(events) != len(plan.steps):
        raise ValueError("plan length does not match the event trace")

    resident = set()
    reads = []
    peak = 0
    total_cost = 0
    consistent = True

    for index, ((kind, version), step) in enumerate(zip(events, plan.steps)):
        if step.kind != kind or step.version != version:
            consistent = False
        for evicted in step.evicted:
            resident.discard(evicted)
        for fetched in step.fetched:
            resident.add(fetched)

        if kind == READ:
            if version not in resident:
                consistent = False
            if version in step.fetched:
                total_cost += costs[version]

        resident_bytes = sum(sizes[v] for v in resident)
        if frozenset(resident) != step.resident:
            consistent = False
        if step.resident_bytes != resident_bytes:
            consistent = False
        if kind == READ:
            reads.append(
                ReadObservation(
                    index=index,
                    version=version,
                    resident_bytes_after=resident_bytes,
                )
            )
        peak = max(peak, resident_bytes)

    capacity_respected = all(
        step.resident_bytes <= plan.capacity for step in plan.steps
    )
    return ReplayReport(
        reads=tuple(reads),
        peak_resident_bytes=peak,
        total_transfer_cost=total_cost,
        consistent=consistent,
        capacity_respected=capacity_respected,
    )
