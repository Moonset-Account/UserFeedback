"""Exact minimax planner for the next refinement read.

State is the per-input refinement path already revealed (empty path = the
published initial layer).  At an undecided state the planner may read any
relevant input that still has branches.  For a chosen read action, nature
reveals one branch ``j`` with known cost ``c_j`` and successor state ``s_j``;
the planner then chooses future reads adaptively.  The minimax value is

    W(s) = 0                                  if the query is decided
                                               or no read remains
    W(s) = min_a max_j ( c_{a,j} + W(s_{a,j}) )   otherwise

and the recommended next read is the action attaining the minimum.  The graph
is small and every read deepens a finite tree, so memoized recursion over the
canonical state key is exact and terminates.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple, Union

from .ast import Expr, collect_input_ids, propagate
from .intervals import ZERO
from .refinement import InputSpec, branches_at, interval_at
from .verdict import Verdict, decide

StateKey = Tuple[Tuple[str, Tuple[int, ...]], ...]
Paths = Mapping[str, Sequence[int]]


@dataclass(frozen=True)
class BranchScore:
    """Minimax contribution of one possible revealed branch."""

    index: int
    interval: object
    cost: Fraction
    continuation_worst_cost: Fraction
    """W(successor): optimal worst-case cost of all later reads."""
    total_worst_cost: Fraction
    """``cost + continuation_worst_cost``."""


@dataclass(frozen=True)
class ActionScore:
    """Worst-case total cost of choosing one input for the next read."""

    input_id: str
    worst_case_cost: Fraction
    """``max_j total_worst_cost`` over the branches of this read."""
    branches: Tuple[BranchScore, ...]


@dataclass(frozen=True)
class NextReadPlan:
    """Result of :meth:`MinimaxPlanner.plan`."""

    verdict: Verdict
    """Current tri-state verdict before any new read."""
    worst_case_cost: Fraction
    """Minimax worst-case total future cost from the current state (``W(s)``)."""
    action: Optional[str]
    """The recommended next read input, or ``None`` when no read is useful."""
    actions: Tuple[ActionScore, ...]
    """All candidate actions sorted by ``(worst_case_cost, input_id)``."""

    @property
    def chosen(self) -> Optional[ActionScore]:
        if self.action is None:
            return None
        for score in self.actions:
            if score.input_id == self.action:
                return score
        return None


def with_path(key: StateKey, input_id: str, path: Tuple[int, ...]) -> StateKey:
    """Return a state key with one input's path replaced."""
    updated = {iid: p for iid, p in key}
    updated[input_id] = path
    return tuple((iid, updated[iid]) for iid in sorted(updated))


class MinimaxPlanner:
    """Computes the minimum-worst-cost next read for small expression graphs."""

    def __init__(
        self,
        inputs: Union[Mapping[str, InputSpec], Iterable[InputSpec]],
        *,
        validate: bool = True,
    ) -> None:
        if isinstance(inputs, Mapping):
            specs: Dict[str, InputSpec] = dict(inputs)
        else:
            specs = {spec.id: spec for spec in inputs}
        if validate:
            for spec in specs.values():
                spec.validate_nesting()
        self.inputs: Mapping[str, InputSpec] = specs

    # ------------------------------------------------------------------ keys
    def make_key(self, expr: Expr, paths: Optional[Paths] = None) -> StateKey:
        """Canonical hashable state for the inputs referenced by ``expr``."""
        paths = paths or {}
        ids = sorted(set(collect_input_ids(expr)))
        return tuple((iid, tuple(paths.get(iid, ()))) for iid in ids)

    def _intervals(self, key: StateKey) -> Dict[str, object]:
        return {iid: interval_at(self.inputs[iid], path) for iid, path in key}

    def _check_ids(self, expr: Expr) -> None:
        missing = [iid for iid in collect_input_ids(expr) if iid not in self.inputs]
        if missing:
            raise KeyError(f"expression references unknown input(s): {sorted(missing)}")

    # ----------------------------------------------------------------- solve
    def plan(
        self,
        expr: Expr,
        threshold: object,
        paths: Optional[Paths] = None,
    ) -> NextReadPlan:
        """Compute the full ranked action plan at the given saved paths."""
        from .intervals import to_fraction  # local import keeps module header light

        t = to_fraction(threshold)  # type: ignore[arg-type]
        self._check_ids(expr)
        key = self.make_key(expr, paths)
        memo: Dict[StateKey, Fraction] = {}

        def value(state: StateKey) -> Fraction:
            """Minimax worst-case remaining cost ``W(state)``."""
            cached = memo.get(state)
            if cached is not None or state in memo:
                return memo[state]

            current_interval = propagate(expr, self._intervals(state))  # type: ignore[arg-type]
            if decide(current_interval, t) is not Verdict.UNKNOWN:
                memo[state] = ZERO
                return ZERO

            best_action_worst: Optional[Fraction] = None
            for iid, path in state:
                branches = branches_at(self.inputs[iid], path)
                if not branches:
                    continue
                action_worst = ZERO
                for index, branch in enumerate(branches):
                    successor = with_path(state, iid, path + (index,))
                    total = branch.cost + value(successor)
                    if total > action_worst:
                        action_worst = total
                if best_action_worst is None or action_worst < best_action_worst:
                    best_action_worst = action_worst

            memo[state] = ZERO if best_action_worst is None else best_action_worst
            return memo[state]

        root_interval = propagate(expr, self._intervals(key))  # type: ignore[arg-type]
        verdict = decide(root_interval, t)
        worst_total = value(key)

        actions: list[ActionScore] = []
        if verdict is Verdict.UNKNOWN:
            for iid, path in key:
                branches = branches_at(self.inputs[iid], path)
                if not branches:
                    continue
                branch_scores: list[BranchScore] = []
                action_worst = ZERO
                for index, branch in enumerate(branches):
                    successor = with_path(key, iid, path + (index,))
                    continuation = value(successor)
                    total = branch.cost + continuation
                    branch_scores.append(
                        BranchScore(
                            index=index,
                            interval=branch.interval,
                            cost=branch.cost,
                            continuation_worst_cost=continuation,
                            total_worst_cost=total,
                        )
                    )
                    if total > action_worst:
                        action_worst = total
                actions.append(
                    ActionScore(
                        input_id=iid,
                        worst_case_cost=action_worst,
                        branches=tuple(branch_scores),
                    )
                )

        actions.sort(key=lambda score: (score.worst_case_cost, score.input_id))
        chosen = actions[0].input_id if actions else None
        return NextReadPlan(
            verdict=verdict,
            worst_case_cost=worst_total,
            action=chosen,
            actions=tuple(actions),
        )

    def best_branch_index(
        self,
        expr: Expr,
        threshold: object,
        paths: Paths,
        input_id: str,
    ) -> int:
        """Return the branch index attaining the worst total for ``input_id``.

        Used by the synthetic adversarial revealer to realize the minimax
        worst case end-to-end.  On ties the smallest index is returned.
        """
        plan = self.plan(expr, threshold, paths)
        score = next((a for a in plan.actions if a.input_id == input_id), None)
        if score is None:
            raise ValueError(f"input {input_id!r} has no available read at this state")
        return max(score.branches, key=lambda branch: branch.total_worst_cost).index
