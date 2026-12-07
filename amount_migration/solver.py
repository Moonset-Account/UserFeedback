"""Exact branch-and-bound solver for the layered amount migration.

The problem is a small pure-integer program:

* one variable ``x_i`` per detail row with ``low_i <= x_i <= high_i``;
* one group-sum constraint per declared layered total (a rounded interval,
  possibly with two excluded integers for half-even);
* objective ``sum(abs(x_i - reference_i))``;
* lexicographic tie break on the variables in original row order.

Only the Python standard library is used.  :class:`BudgetExceeded` is raised
if a configured node budget is exhausted.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Set, Tuple

from .model import (
    LEVELS,
    DetailRow,
    GroupSpec,
    GroupTotal,
    LevelConfig,
    feasible_sum_bounds,
)


class BudgetExceeded(RuntimeError):
    """Raised when the search node budget is exhausted before termination."""


def _build_groups(
    rows: Sequence[DetailRow],
    level_configs: Dict[str, LevelConfig],
    totals: Sequence[GroupTotal],
    disable_range: Optional[Set[int]] = None,
) -> Tuple[List[GroupSpec], Dict[int, int], Dict[int, int]]:
    """Collect group constraints and compute effective variable domains.

    ``disable_range`` lists row ids whose candidate-range constraint is
    suspended (used by the MUS deletion filter); those rows fall back to a
    finite envelope derived from the always-present non-negativity rule and
    the remaining group constraints.
    """
    disable_range = disable_range or set()

    buckets: Dict[Tuple[str, str], List[int]] = {}
    for row in rows:
        for gk in (
            ("category", row.category),
            ("month", row.month),
            ("ledger", "*"),
        ):
            buckets.setdefault(gk, []).append(row.row_id)

    total_index = {(t.level, t.key): t.recorded for t in totals}
    groups: List[GroupSpec] = []
    for level in LEVELS:
        cfg = level_configs[level]
        present = sorted((gk for gk in buckets if gk[0] == level))
        # A total whose group has no detail row still constrains the empty
        # sum (which is necessarily zero); keep it so the contradiction is
        # detectable and explainable.
        declared = sorted(
            (level, key)
            for (lv, key) in total_index
            if lv == level
        )
        for gk in sorted(set(present) | set(declared)):
            members = tuple(sorted(buckets.get(gk, ())))
            if gk not in total_index:
                continue  # group without an old total imposes no constraint
            recorded = total_index[gk]
            low, high, excluded = feasible_sum_bounds(recorded, cfg.scale, cfg.rule)
            groups.append(GroupSpec(level, gk[1], members, low, high, excluded))

    dom_low: Dict[int, int] = {}
    dom_high: Dict[int, int] = {}
    for row in rows:
        if row.row_id in disable_range:
            dom_low[row.row_id] = 0
            dom_high[row.row_id] = 0
        else:
            dom_low[row.row_id] = row.candidate_low
            dom_high[row.row_id] = row.candidate_high

    # Expand suspended ranges to a finite envelope containing every solution
    # of the remaining constraints.  Non-negativity is an unconditional rule
    # of the table schema, so the envelope floor stays at zero.
    for g in groups:
        active = [i for i in g.members if i not in disable_range]
        min_others = sum(max(0, dom_low[i]) for i in active)
        max_others = sum(dom_high[i] for i in active)
        for i in g.members:
            if i in disable_range:
                dom_low[i] = min(dom_low[i], g.low - max_others)
                dom_high[i] = max(dom_high[i], g.high - min_others)
    for rid in disable_range:
        dom_low[rid] = max(0, dom_low[rid])
        dom_high[rid] = max(dom_high[rid], dom_low[rid])

    return groups, dom_low, dom_high


class Solver:
    """Exact solver over a fixed set of rows, levels, totals and domains."""

    def __init__(
        self,
        rows: Sequence[DetailRow],
        level_configs: Dict[str, LevelConfig],
        totals: Sequence[GroupTotal],
        disable_range: Optional[Set[int]] = None,
    ) -> None:
        self.rows = sorted(rows, key=lambda r: r.row_id)
        self.n = len(self.rows)
        self.ids = [r.row_id for r in self.rows]
        self.refs = [r.reference for r in self.rows]
        self.ref_by_id = {r.row_id: r.reference for r in self.rows}
        self.groups, self.dom_low, self.dom_high = _build_groups(
            self.rows, level_configs, totals, disable_range
        )
        self.groups_of: Dict[int, List[GroupSpec]] = {rid: [] for rid in self.ids}
        for g in self.groups:
            for rid in g.members:
                self.groups_of[rid].append(g)

        # Constraint-first variable order for feasibility / optimization.
        self.search_order = sorted(
            range(self.n),
            key=lambda d: (
                -len(self.groups_of[self.ids[d]]),
                self.dom_high[self.ids[d]] - self.dom_low[self.ids[d]],
                self.ids[d],
            ),
        )
        # Original row order, used to extract the lexicographic tie breaker.
        self.row_order = list(range(self.n))

    # ------------------------------------------------------------------ #
    def _ring_values(self, rid: int) -> List[int]:
        """Domain values closest to the reference first; ties -> smaller."""
        lo, hi = self.dom_low[rid], self.dom_high[rid]
        ref = min(max(self.ref_by_id[rid], lo), hi)
        out = [ref]
        for step in range(1, hi - lo + 1):
            if ref - step >= lo:
                out.append(ref - step)
            if ref + step <= hi:
                out.append(ref + step)
        return out

    def _pruned_window(
        self, rid: int, assign: Dict[int, int]
    ) -> Optional[Tuple[int, int]]:
        """Intersect the variable domain with every live group interval."""
        lo, hi = self.dom_low[rid], self.dom_high[rid]
        for g in self.groups_of[rid]:
            fixed_sum = 0
            min_rest = 0
            max_rest = 0
            for m in g.members:
                if m == rid:
                    continue
                if m in assign:
                    fixed_sum += assign[m]
                else:
                    min_rest += self.dom_low[m]
                    max_rest += self.dom_high[m]
            lo = max(lo, g.low - fixed_sum - max_rest)
            hi = min(hi, g.high - fixed_sum - min_rest)
            if lo > hi:
                return None
        return lo, hi

    def _leaf_ok(self, assign: Dict[int, int]) -> bool:
        for g in self.groups:
            total = sum(assign[m] for m in g.members)
            if total < g.low or total > g.high or total in g.excluded:
                return False
        return True

    # ------------------------------------------------------------------ #
    def _dfs(
        self,
        mode: str,
        budget: int,
        upper_bound: Optional[int] = None,
    ) -> Tuple[Optional[Dict[int, int]], Optional[int], int]:
        """Modes: ``feasible`` / ``minimize`` / ``lex``.

        ``feasible`` returns the first feasible leaf (any objective).
        ``minimize`` explores the whole tree with branch-and-bound against
        the incumbent and returns an optimal assignment.
        ``lex`` requires an exact objective equal to ``upper_bound`` and
        traverses variables in original row order with ascending values, so
        the first leaf is the lexicographically smallest optimum.
        """
        order = self.row_order if mode == "lex" else self.search_order
        assign: Dict[int, int] = {}
        nodes = 0
        best: Optional[Dict[int, int]] = None
        best_obj: Optional[int] = None

        def min_remaining_cost(k: int) -> int:
            """Smallest deviation still achievable by variables after k."""
            total = 0
            for j in range(k + 1, self.n):
                rid_j = self.ids[order[j]]
                ref_j = self.ref_by_id[rid_j]
                if ref_j < self.dom_low[rid_j]:
                    total += self.dom_low[rid_j] - ref_j
                elif ref_j > self.dom_high[rid_j]:
                    total += ref_j - self.dom_high[rid_j]
            return total

        def walk(k: int, cur_obj: int) -> bool:
            nonlocal nodes, best, best_obj
            nodes += 1
            if nodes > budget:
                raise BudgetExceeded(f"node budget {budget} exhausted")

            if k == self.n:
                if not self._leaf_ok(assign):
                    return False
                if mode == "lex":
                    if cur_obj != upper_bound:
                        return False
                    best = dict(assign)
                    best_obj = cur_obj
                    return True
                if best_obj is None or cur_obj < best_obj:
                    best_obj = cur_obj
                    best = dict(assign)
                return False  # keep searching for further improvements

            rid = self.ids[order[k]]
            window = self._pruned_window(rid, assign)
            if window is None:
                return False
            wlo, whi = window

            if mode == "lex":
                target = upper_bound or 0
                # Exact-objective reachability: the partial cost must not
                # already exceed the target, and the cheapest completion must
                # be able to keep it at or below the target.  The leaf check
                # then enforces equality, so undershooting branches are simply
                # discarded there rather than pruned speculatively.
                if cur_obj > target or cur_obj + min_remaining_cost(k) > target:
                    return False

            if mode == "minimize":
                values = self._ring_values(rid)
            else:
                values = range(self.dom_low[rid], self.dom_high[rid] + 1)

            for v in values:
                if v < wlo or v > whi:
                    continue
                new_obj = cur_obj + abs(v - self.ref_by_id[rid])
                if mode == "minimize" and best_obj is not None and new_obj >= best_obj:
                    continue
                if mode == "lex":
                    # Only assignments reaching exactly ``upper_bound`` are
                    # admissible; this also prunes every partial assignment
                    # whose minimal remaining cost already exceeds it.
                    if new_obj > (upper_bound or 0):
                        continue
                assign[rid] = v
                found = walk(k + 1, new_obj)
                del assign[rid]
                if found and mode in ("feasible", "lex"):
                    return True
            return best is not None

        walk(0, 0)
        if best is None:
            return None, None, nodes
        return best, best_obj, nodes

    # ------------------------------------------------------------------ #
    # Public entry points
    # ------------------------------------------------------------------ #
    def feasible(self, budget: int = 10**9) -> bool:
        if self.n == 0:
            return not self.groups
        assignment, _, _ = self._dfs("feasible", budget)
        return assignment is not None

    def minimize(
        self, budget: int = 10**9
    ) -> Tuple[Optional[Dict[int, int]], Optional[int]]:
        """Return ``(assignment_by_row_id, objective)`` or ``(None, None)``."""
        if self.n == 0:
            return ({}, 0) if not self.groups else (None, None)
        assignment, obj, _ = self._dfs("minimize", budget)
        if assignment is None:
            return None, None
        return dict(assignment), obj

    def lex_min_at_objective(
        self, objective: int, budget: int = 10**9
    ) -> Optional[Dict[int, int]]:
        """Lexicographically smallest assignment (row order) at exact objective."""
        if self.n == 0:
            return {} if objective == 0 and not self.groups else None
        assignment, _, _ = self._dfs("lex", budget, upper_bound=objective)
        return None if assignment is None else dict(assignment)
