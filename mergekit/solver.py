"""Combination solver and top-level merge report.

The pending choices form a finite CSP: each :class:`~mergekit.merge.Conflict`
has a small domain of options (normally two).  Every complete assignment is
assembled into a full multi-table :class:`~mergekit.model.Database` and
checked with :func:`~mergekit.constraints.check_database`.  The enumeration is
exact (the problem statement's canonical case is a 2 x 2 space with a single
allowed combination).

From the feasible combinations the report derives, per conflict, exactly the
option values that can still be extended to a complete feasible database,
plus one sample table set per feasible combination.  If none exists, an
:class:`~mergekit.core.UnsatCore` is computed and the baseline snapshot is
retained.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .constraints import Violation, check_database
from .core import UnsatCore, extract_unsat_core
from .merge import Conflict, MergePlan, build_candidate, build_merge_plan
from .model import Database, Schema


@dataclass
class FeasibleCombination:
    """One globally feasible resolution of all pending choices."""

    assignment: dict[str, str]
    choice_values: dict[str, Any]
    database: Database

    def to_dict(self) -> dict[str, Any]:
        from .model import records_from_database

        return {
            "assignment": dict(self.assignment),
            "choice_values": dict(self.choice_values),
            "tables": records_from_database(self.database),
        }


@dataclass
class ConflictAnalysis:
    """Viability analysis for one conflict."""

    conflict: Conflict
    viable_option_ids: tuple[str, ...]
    feasible_combo_count: int

    @property
    def viable_options(self) -> tuple[Any, ...]:
        return tuple(
            opt for opt in self.conflict.options if opt.id in self.viable_option_ids
        )

    @property
    def viable_values(self) -> tuple[Any, ...]:
        """Cell values / descriptors of options that extend to a feasible DB."""
        values: list[Any] = []
        for opt in self.viable_options:
            if self.conflict.kind == "column_value":
                values.append(opt.value)
            elif opt.deleted:
                values.append(None)
            else:
                values.append(dict(opt.row_values or {}))
        return tuple(values)


@dataclass
class MergeReport:
    """Result of :func:`merge_branches`."""

    schema: Schema
    plan: MergePlan
    feasible: bool
    combinations: list[FeasibleCombination] = field(default_factory=list)
    conflict_analyses: list[ConflictAnalysis] = field(default_factory=list)
    unsat_core: UnsatCore | None = None
    leaves_examined: int = 0

    # -- convenient views -------------------------------------------------

    @property
    def conflicts(self) -> tuple[Conflict, ...]:
        return self.plan.conflicts

    @property
    def samples(self) -> list[Database]:
        """One complete multi-table sample database per feasible combination."""
        return [combo.database for combo in self.combinations]

    @property
    def feasible_count(self) -> int:
        return len(self.combinations)

    def viable_values(self) -> dict[str, list[Any]]:
        """Map conflict id -> the option values that remain extendable."""
        return {
            analysis.conflict.id: list(analysis.viable_values)
            for analysis in self.conflict_analyses
        }

    def retained_snapshot(self) -> Database:
        """The original baseline snapshot, untouched (used on no-solution)."""
        return self.plan.base.copy()

    def choose_sample(self, index: int = 0) -> Database:
        """Return a chosen feasible complete version (all tables, one version)."""
        if not self.feasible:
            raise ValueError("merge is not feasible; the baseline snapshot is retained")
        return self.combinations[index].database

    def to_dict(self) -> dict[str, Any]:
        from .model import records_from_database

        return {
            "feasible": self.feasible,
            "leaves_examined": self.leaves_examined,
            "conflicts": [
                {
                    "id": c.id,
                    "table": c.table,
                    "rid": c.rid,
                    "kind": c.kind,
                    "column": c.column,
                    "title": c.title,
                    "options": [
                        {
                            "id": o.id,
                            "source": o.source,
                            "label": o.label,
                            "value": o.value,
                            "deleted": o.deleted,
                            "row_values": dict(o.row_values) if o.row_values else None,
                        }
                        for o in c.options
                    ],
                }
                for c in self.plan.conflicts
            ],
            "conflict_viable_values": self.viable_values(),
            "combinations": [c.to_dict() for c in self.combinations],
            "unsat_core": self.unsat_core.to_dict() if self.unsat_core else None,
            "retained_baseline": records_from_database(self.plan.base),
        }


def enumerate_assignments(
    plan: MergePlan,
) -> tuple[
    list[FeasibleCombination],
    int,
    list[tuple[dict[str, str], tuple[Violation, ...]]],
]:
    """Exhaustively enumerate every conflict combination.

    Returns feasible combinations, the number of leaves examined, and the
    full ``(assignment, violations)`` record for every leaf.
    """
    conflicts = plan.conflicts
    feasible: list[FeasibleCombination] = []
    leaf_records: list[tuple[dict[str, str], tuple[Violation, ...]]] = []
    assignment: dict[str, str] = {}
    leaves = 0

    def visit(index: int) -> None:
        nonlocal leaves
        if index == len(conflicts):
            leaves += 1
            db = build_candidate(plan, assignment)
            violations = tuple(check_database(plan.schema, db))
            leaf_records.append((dict(assignment), violations))
            if not violations:
                choice_values: dict[str, Any] = {}
                for conflict in conflicts:
                    option = conflict.option(assignment[conflict.id])
                    if conflict.kind == "column_value":
                        choice_values[conflict.id] = option.value
                    elif option.deleted:
                        choice_values[conflict.id] = None
                    else:
                        choice_values[conflict.id] = dict(option.row_values or {})
                feasible.append(
                    FeasibleCombination(
                        assignment=dict(assignment),
                        choice_values=choice_values,
                        database=db,
                    )
                )
            return

        conflict = conflicts[index]
        for option in conflict.options:
            assignment[conflict.id] = option.id
            visit(index + 1)
        assignment.pop(conflict.id, None)

    visit(0)
    return feasible, leaves, leaf_records


def analyze_plan(plan: MergePlan) -> MergeReport:
    """Run the global constraint solver over a prepared :class:`MergePlan`."""
    feasible, leaves, leaf_records = enumerate_assignments(plan)

    analyses: list[ConflictAnalysis] = []
    for conflict in plan.conflicts:
        viable_ids: list[str] = []
        for option in conflict.options:
            if any(
                combo.assignment.get(conflict.id) == option.id
                for combo in feasible
            ):
                viable_ids.append(option.id)
        analyses.append(ConflictAnalysis(
            conflict=conflict,
            viable_option_ids=tuple(viable_ids),
            feasible_combo_count=len(feasible),
        ))

    core: UnsatCore | None = None
    if not feasible:
        core = extract_unsat_core(plan, leaf_records)

    return MergeReport(
        schema=plan.schema,
        plan=plan,
        feasible=bool(feasible),
        combinations=feasible,
        conflict_analyses=analyses,
        unsat_core=core,
        leaves_examined=leaves,
    )


def merge_branches(
    schema: Schema,
    baseline: Database | dict[str, dict[Any, dict[str, Any]]],
    left: Database | dict[str, dict[Any, dict[str, Any]]],
    right: Database | dict[str, dict[Any, dict[str, Any]]],
) -> MergeReport:
    """Merge two branches from one baseline and solve the global constraints.

    Parameters
    ----------
    schema:
        Declared tables, columns/nullability, composite unique keys and
        business-key foreign keys.
    baseline, left, right:
        Native snapshot mappings ``{table: {stable_rid: {column: value}}}``
        or :class:`Database` instances.  Inputs are never mutated.

    Returns
    -------
    MergeReport
        ``feasible`` tells whether any conflict combination satisfies all
        constraints across all tables in the version queue.  When feasible,
        ``conflict_analyses`` lists extendable option values per conflict and
        ``samples`` contains complete sample table sets.  When infeasible,
        ``unsat_core`` locates the incompatible constraints and changes and
        ``retained_snapshot()`` gives back the untouched baseline.
    """
    plan = build_merge_plan(schema, baseline, left, right)
    return analyze_plan(plan)


# Descriptive alias matching the task wording.
merge_snapshots = merge_branches


def publish_version(report: MergeReport, combination_index: int = 0) -> Database:
    """Return one complete, constraint-clean multi-table version to publish.

    The version queue is published atomically: the returned
    :class:`~mergekit.model.Database` contains every declared table and was
    validated as a whole.  Raises ``ValueError`` when the report is infeasible
    (in that case the caller must keep the baseline snapshot).
    """
    return report.choose_sample(combination_index)
