"""Stateful expression evaluator with cross-query layer reuse.

An :class:`Evaluator` owns the known input specifications and the already
revealed refinement path of every input.  Each :meth:`query` starts from the
saved layers (so a later threshold query never re-reads paid layers), runs the
minimax-guided read loop until the strict comparison is decided or no
refinement remains, and persists the newly revealed layers.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Mapping, Optional, Union

from .ast import Expr, GreaterThan, collect_input_ids, propagate
from .intervals import ZERO, Interval, to_fraction
from .planner import MinimaxPlanner, NextReadPlan
from .refinement import InputSpec, branches_at, interval_at
from .revealers import select_branch
from .verdict import QueryResult, ReadRecord, Verdict, decide


class Evaluator:
    """Evaluate threshold queries over shared, lazily refined inputs."""

    def __init__(
        self,
        inputs: Union[Mapping[str, InputSpec], Iterable[InputSpec]],
        *,
        planner: Optional[MinimaxPlanner] = None,
    ) -> None:
        if isinstance(inputs, Mapping):
            specs: dict[str, InputSpec] = dict(inputs)
        else:
            specs = {spec.id: spec for spec in inputs}
        if not specs:
            raise ValueError("Evaluator requires at least one input specification")
        self._specs: Mapping[str, InputSpec] = specs
        self._planner = planner or MinimaxPlanner(specs)
        # Saved refinement position per input; () is the free initial layer.
        self._paths: dict[str, tuple[int, ...]] = {iid: () for iid in specs}
        self.total_cost: Fraction = ZERO
        """Cumulative cost of all reads performed by this evaluator."""

    # ------------------------------------------------------------- state API
    @property
    def planner(self) -> MinimaxPlanner:
        return self._planner

    @property
    def specs(self) -> Mapping[str, InputSpec]:
        return self._specs

    def paths_map(self) -> dict[str, tuple[int, ...]]:
        """Return a copy of the saved refinement paths."""
        return dict(self._paths)

    def interval_of(self, input_id: str) -> Interval:
        """Current saved interval of one input."""
        try:
            return interval_at(self._specs[input_id], self._paths[input_id])
        except KeyError as exc:
            raise KeyError(f"unknown input {input_id!r}") from exc

    def snapshot(self) -> dict[str, Interval]:
        """Copy of all currently saved input intervals."""
        return {iid: self.interval_of(iid) for iid in self._specs}

    def reset(self) -> None:
        """Forget revealed layers and cumulative cost (specs stay fixed)."""
        self._paths = {iid: () for iid in self._specs}
        self.total_cost = ZERO

    def _check_ids(self, expr: Expr) -> None:
        missing = [iid for iid in collect_input_ids(expr) if iid not in self._specs]
        if missing:
            raise KeyError(f"expression references unknown input(s): {sorted(missing)}")

    @staticmethod
    def _unpack(expr: Union[Expr, GreaterThan], threshold: Optional[object]):
        if isinstance(expr, GreaterThan):
            if threshold is not None:
                raise TypeError("a GreaterThan query already carries its threshold")
            return expr.expr, expr.threshold
        if threshold is None:
            raise TypeError("query() requires a threshold, e.g. evaluator.query(expr, 5)")
        return expr, to_fraction(threshold)

    # ------------------------------------------------------------- planning
    def plan_next(
        self,
        expr: Union[Expr, GreaterThan],
        threshold: Optional[object] = None,
    ) -> NextReadPlan:
        """Plan the minimum-worst-cost next read from the saved layers."""
        numeric_expr, t = self._unpack(expr, threshold)
        self._check_ids(numeric_expr)
        return self._planner.plan(numeric_expr, t, self._paths)

    # ------------------------------------------------------------- execution
    def query(
        self,
        expr: Union[Expr, GreaterThan],
        threshold: Optional[object] = None,
        *,
        revealer: object = None,
    ) -> QueryResult:
        """Run one threshold query to a verdict (TRUE/FALSE/UNKNOWN).

        The read loop uses the minimax plan at every state, so the actually
        chosen reads are adaptively optimal for the revealed branches.
        """
        numeric_expr, t = self._unpack(expr, threshold)
        self._check_ids(numeric_expr)

        start_plan = self._planner.plan(numeric_expr, t, self._paths)
        planned_worst = start_plan.worst_case_cost

        records: list[ReadRecord] = []
        query_cost = ZERO
        step = 0
        verdict = Verdict.UNKNOWN
        final_interval: Optional[Interval] = None

        while True:
            intervals = {
                iid: self.interval_of(iid) for iid in collect_input_ids(numeric_expr)
            }
            final_interval = propagate(numeric_expr, intervals)
            verdict = decide(final_interval, t)
            if verdict is not Verdict.UNKNOWN:
                break

            plan = self._planner.plan(numeric_expr, t, self._paths)
            chosen_id = plan.action
            if chosen_id is None:
                # No refinement remains for any relevant input: precision
                # exhausted while the interval still crosses the threshold.
                verdict = Verdict.UNKNOWN
                break

            if revealer is None:
                raise RuntimeError(
                    f"query needs to read input {chosen_id!r} but no revealer was "
                    "supplied; pass a ScriptedRevealer/RandomRevealer or a callable "
                    "that reveals the actual branch"
                )

            path = self._paths[chosen_id]
            branches = branches_at(self._specs[chosen_id], path)
            branch_index = select_branch(revealer, chosen_id, branches)
            branch = branches[branch_index]

            self._paths[chosen_id] = path + (branch_index,)
            query_cost += branch.cost
            self.total_cost += branch.cost
            step += 1
            records.append(
                ReadRecord(
                    step=step,
                    input_id=chosen_id,
                    branch_index=branch_index,
                    cost=branch.cost,
                    interval=branch.interval,
                    depth=len(self._paths[chosen_id]),
                )
            )

        assert final_interval is not None
        return QueryResult(
            verdict=verdict,
            threshold=t,
            interval=final_interval,
            cost=query_cost,
            reads=tuple(records),
            planned_worst_case_cost=planned_worst,
        )

    # Readable aliases
    evaluate = query
    ask = query
