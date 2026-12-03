"""Access-path planner.

Enumerates every non-empty subset of the (at most eight) partial indexes,
asks the :class:`~access_path_planner.solver.CounterexampleSolver` whether
the merge is complete for *every* parameter binding in the declared ranges
and *every* legal row, prices each merge as the sum of its index scan costs,
and returns the cheapest complete plan alongside full-table scan.
"""

from __future__ import annotations

from typing import Optional, Sequence, Union

from .model import (
    CombinationReport,
    Plan,
    PlanResult,
    PlannerConfig,
    Witness,
)
from .solver import CounterexampleSolver


class Planner:
    """Plan an access path for one :class:`PlannerConfig`."""

    def __init__(self, config: PlannerConfig):
        self.config = config
        self.solver = CounterexampleSolver(config)

    # -- per-combination analysis --------------------------------------
    def check_combination(
        self, index_names: Union[str, Sequence[str]]
    ) -> CombinationReport:
        """Analyse one index combination (computes/caches its witness)."""
        if isinstance(index_names, str):
            names = (index_names,)
        else:
            names = tuple(index_names)
        key = self.config.canonical_index_names(names)

        witness = self.solver.find(key)
        cost = sum(self.config.index(name).scan_cost for name in key)
        return CombinationReport(
            kind="index_merge",
            index_names=key,
            cost=cost,
            complete=witness is None,
            witness=witness,
        )

    def witness_for(
        self, index_names: Union[str, Sequence[str]]
    ) -> Optional[Witness]:
        return self.check_combination(index_names).witness

    # -- planning -------------------------------------------------------
    def plan(self) -> PlanResult:
        config = self.config
        indexes = config.indexes
        n = len(indexes)

        reports: list[CombinationReport] = []
        index_reports: dict[tuple[str, ...], CombinationReport] = {}

        # All non-empty subsets, in a stable bit-mask order; names are later
        # canonicalised to declaration order inside check_combination.
        for mask in range(1, 1 << n):
            subset = tuple(
                indexes[i].name for i in range(n) if (mask >> i) & 1
            )
            report = self.check_combination(subset)
            reports.append(report)
            index_reports[report.index_names] = report

        full_scan = CombinationReport(
            kind="full_scan",
            index_names=(),
            cost=config.table_scan_cost,
            complete=True,  # a full scan evaluates the query on every row
            witness=None,
        )

        complete_candidates: list[CombinationReport] = [
            full_scan,
            *(r for r in reports if r.complete),
        ]
        best_report = min(
            complete_candidates,
            key=lambda r: (
                r.cost,
                # On exact cost ties prefer an index merge, then fewer
                # indexes, then lexicographic name order (deterministic).
                0 if r.kind == "index_merge" else 1,
                len(r.index_names),
                r.index_names,
            ),
        )
        best = Plan(
            kind=best_report.kind,
            index_names=best_report.index_names,
            cost=best_report.cost,
        )

        return PlanResult(
            config=config,
            best=best,
            full_scan=full_scan,
            reports=reports,
            index_reports=index_reports,
        )


def plan_access_paths(config: PlannerConfig) -> PlanResult:
    """Convenience functional entry point."""
    return Planner(config).plan()
