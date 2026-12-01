"""Search for the single size table minimising the worst-case page peak.

The same table (same slot sizes and per-class run lengths) is applied to every
trace in the known trace set -- switching tables between traces is forbidden.
All subsets of one to four distinct candidate size classes are enumerated;
for each table every trace is planned exhaustively by
:func:`slab_alloc.engine.simulate`.  Tables are ranked lexicographically by

1. the maximum per-trace peak page count (the objective), then
2. the total cumulative in-slot waste across all traces (tie-breaker).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Dict, Sequence

from .engine import InfeasibleTrace, simulate
from .model import Allocation, Schedule, SizeClass

__all__ = ["OptimizationResult", "optimize_size_table", "MAX_SIZE_CLASSES"]

MAX_SIZE_CLASSES = 4


@dataclass
class OptimizationResult:
    """Outcome of :func:`optimize_size_table`.

    Attributes
    ----------
    classes:
        The winning size table (ordered by ascending slot size).
    worst_peak_pages:
        Maximum of the per-trace peaks; the value being minimised.
    total_slot_waste:
        Sum of the per-trace cumulative in-slot waste (tie-breaker).
    schedules:
        One concrete, replayable :class:`Schedule` per trace, including every
        assigned address and the exact event at which pages are returned.
    evaluated_tables:
        Number of feasible tables that were fully evaluated.
    skipped_tables:
        Number of tables rejected up front because some allocation fit no
        class.
    """

    classes: tuple
    worst_peak_pages: int
    total_slot_waste: int
    schedules: Dict[str, Schedule]
    evaluated_tables: int = 0
    skipped_tables: int = 0
    page_size: int = 4096

    def format_report(self) -> str:
        lines = [
            "Selected size table:",
            *[
                f"  slot={sc.slot_size:>5} B  run={sc.run_pages} page(s) "
                f"capacity={(sc.run_pages * self.page_size) // sc.slot_size} slots"
                for sc in self.classes
            ],
            f"Worst-case peak: {self.worst_peak_pages} pages "
            f"(highest tail page number; max page index "
            f"{self.worst_peak_pages - 1})",
            f"Total cumulative in-slot waste: {self.total_slot_waste} B",
            f"Tables evaluated: {self.evaluated_tables}, "
            f"skipped as infeasible: {self.skipped_tables}",
            "",
        ]
        for name, schedule in self.schedules.items():
            lines.append(f"trace {name}: peak={schedule.peak_pages} pages, "
                         f"waste={schedule.cumulative_slot_waste} B")
            for action in schedule.actions:
                lines.append(f"    {action}")
            lines.append("")
        return "\n".join(lines)


def _table_feasible(traces: Dict[str, Sequence],
                    classes: Sequence[SizeClass]) -> bool:
    slot_sizes = sorted(sc.slot_size for sc in classes)
    for trace in traces.values():
        for event in trace:
            if isinstance(event, Allocation) and event.size > slot_sizes[-1]:
                return False
    return True


def optimize_size_table(
    traces: Dict[str, Sequence],
    candidate_classes: Sequence[SizeClass],
    page_size: int = 4096,
    max_classes: int = MAX_SIZE_CLASSES,
) -> OptimizationResult:
    """Enumerate size tables and return the worst-peak-minimising one.

    Parameters
    ----------
    traces:
        Mapping of trace name to an event list made of
        :class:`~slab_alloc.model.Allocation` and
        :class:`~slab_alloc.model.Free` events.  Each trace contains at most
        twelve allocations.
    candidate_classes:
        Candidate size classes to choose from.  A table is any sub-set of one
        to ``max_classes`` candidates; candidates must have distinct slot
        sizes.
    page_size:
        Page geometry in bytes (power of two).
    max_classes:
        Maximum number of classes in a table (at most four).
    """
    if not traces:
        raise ValueError("at least one trace is required")
    if max_classes < 1 or max_classes > MAX_SIZE_CLASSES:
        raise ValueError(f"max_classes must be in 1..{MAX_SIZE_CLASSES}")
    candidates = tuple(candidate_classes)
    if len({c.slot_size for c in candidates}) != len(candidates):
        raise ValueError("candidate classes must have distinct slot sizes")

    best: OptimizationResult | None = None
    evaluated = 0
    skipped = 0

    for width in range(1, min(max_classes, len(candidates)) + 1):
        for combo in combinations(candidates, width):
            classes = tuple(sorted(combo, key=lambda sc: sc.slot_size))
            if not _table_feasible(traces, classes):
                skipped += 1
                continue
            schedules: Dict[str, Schedule] = {}
            try:
                for name, trace in traces.items():
                    schedules[name] = simulate(trace, classes, page_size)
            except InfeasibleTrace:
                skipped += 1
                continue
            evaluated += 1
            worst_peak = max(s.peak_pages for s in schedules.values())
            total_waste = sum(s.cumulative_slot_waste for s in schedules.values())
            if (best is None
                    or (worst_peak, total_waste)
                    < (best.worst_peak_pages, best.total_slot_waste)):
                best = OptimizationResult(
                    classes=classes,
                    worst_peak_pages=worst_peak,
                    total_slot_waste=total_waste,
                    schedules=schedules,
                    evaluated_tables=0,
                    skipped_tables=0,
                    page_size=page_size,
                )

    if best is None:
        raise InfeasibleTrace(
            "no candidate table can serve every trace "
            "(some object exceeds every candidate slot size)"
        )
    best.evaluated_tables = evaluated
    best.skipped_tables = skipped
    return best
