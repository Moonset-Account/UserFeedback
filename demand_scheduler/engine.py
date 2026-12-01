"""Exact solver: memoised minimax dynamic programming over the info tree.

The DP is exact over the discrete action space.  To keep the hot recursion
fast while retaining exact arithmetic, all quantities entering the DP are
mapped to integers through a per-problem scale ``K`` built as the least common
multiple of the denominators of every Fraction that can appear in grid draws,
window sums, tariffs and the demand coefficient.  The DP objective is then
``K**2 * bill`` for every policy, so minimisation and the minimax composition
are unchanged exactly.  The final reported bills always come from the exact
:class:`fractions.Fraction` simulator.

State at the start of segment ``t`` (integer-scaled)::

    (soc_steps, G_{t-2}, G_{t-1}, H_peak)

where ``G = K * grid_draw`` and ``H_peak`` is the largest three-window **sum**
``G_{e-2}+G_{e-1}+G_e`` seen so far (``None`` at t=0).  Carrying window sums
avoids division by three inside the state.

Value recurrence (scaled objective units)::

    V(n,t,s) = min_u [ priceK[t]*G_t + max_c V(c,t+1,s_after) ]   (t<T-1)
    V(n,T-1,s) = min_u [ priceK[T-1]*G + dc*H_peak_after ]

with ``priceK[t] = K*p_t`` and ``dc = K*(demand_price/segment_hours/3)``; the
terminal demand term equals ``K**2 * demand_charge``.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace
from fractions import Fraction
from typing import Optional

from .evaluate import simulate_tree_policy
from .model import InfeasibleError, Problem, action_violations, grid_draw_for_u
from .solution import ActionRow, ClairvoyantResult, Solution, SolverStats
from .tree import InfoTree, build_tree

ScaledState = tuple[int, int, int, Optional[int]]


def _lcm(a: int, b: int) -> int:
    return abs(a * b) // math.gcd(abs(a), abs(b))


class ScaledContext:
    """Integer scaling tables for one problem."""

    def __init__(self, problem: Problem):
        self.problem = problem
        b = problem.battery
        u_lo = -b.discharge_rate_steps
        u_hi = b.charge_rate_steps

        # Exact grid draws for every segment and every globally possible u.
        self.g_exact: dict[int, dict[int, Fraction]] = {}
        denom_lcm = 1
        for t in range(problem.T):
            table: dict[int, Fraction] = {}
            for u in range(u_lo, u_hi + 1):
                g = grid_draw_for_u(problem.loads[t], b, u)
                table[u] = g
                denom_lcm = _lcm(denom_lcm, g.denominator)
            self.g_exact[t] = table
        for x in problem.pre_draws:
            denom_lcm = _lcm(denom_lcm, x.denominator)
        for p in problem.prices:
            denom_lcm = _lcm(denom_lcm, p.denominator)
        demand_per_window = problem.demand_rate / 3  # dr * (mean = sum/3)
        denom_lcm = _lcm(denom_lcm, demand_per_window.denominator)

        self.K = denom_lcm
        self.price_k = [int(self.K * p) for p in problem.prices]
        self.dc = int(self.K * demand_per_window)  # coefficient on H_peak
        self.pre_g = (
            int(self.K * problem.pre_draws[0]),
            int(self.K * problem.pre_draws[1]),
        )
        # Scaled grid draws G[t][u].
        self.g_k: list[dict[int, int]] = [
            {u: int(self.K * g) for u, g in table.items()}
            for table in self.g_exact.values()
        ]

    def cap_k(self, cap: Optional[Fraction]) -> Optional[int]:
        return None if cap is None else int(self.K * cap)


def solve(problem: Problem, *, clairvoyant: bool = False) -> Solution:
    """Solve the minimax scheduling problem (see module docstring)."""
    started = time.perf_counter()
    tree = build_tree(problem)
    T = problem.T
    b = problem.battery
    ctx = ScaledContext(problem)
    K = ctx.K

    cache: dict[tuple, Optional[int]] = {}
    choice_map: dict[tuple, int] = {}
    stats = SolverStats(tree_nodes=len(tree.nodes), tree_roots=len(tree.roots))

    initial_state: ScaledState = (
        b.initial_soc,
        ctx.pre_g[0],
        ctx.pre_g[1],
        None,
    )

    def feasible_u(node, soc: int) -> list[tuple[int, int]]:
        """Return ``(u, G_scaled)`` actions feasible at this node/state."""
        t = node.depth
        lo = max(-b.discharge_rate_steps, -soc)
        hi = min(b.charge_rate_steps, b.capacity_steps - soc)
        cap_k = ctx.cap_k(node.group_cap)
        floor = node.floor_soc_end
        out: list[tuple[int, int]] = []
        gtable = ctx.g_k[t]
        for u in range(lo, hi + 1):
            soc_end = soc + u
            if soc_end < 0 or soc_end > b.capacity_steps:
                continue
            G = gtable[u]
            # g >= 0 is exact-equivalent to G >= 0 under positive scaling.
            if G < 0:
                continue
            if cap_k is not None and G > cap_k:
                continue
            if floor is not None and soc_end < floor:
                continue
            out.append((u, G))
        return out

    def solve_node(nid: int, t: int, st: ScaledState) -> Optional[int]:
        soc, g2, g1, h_peak = st
        key = (nid, soc, g2, g1, h_peak)
        cached = cache.get(key)
        if key in cache:
            return cached
        stats.dp_states += 1

        best_value: Optional[int] = None
        best_u: Optional[int] = None

        for u, G in feasible_u(tree.nodes[nid], soc):
            stats.action_evaluations += 1
            soc_end = soc + u
            h_win = g2 + g1 + G
            new_peak = h_win if h_peak is None else max(h_peak, h_win)

            if t == T - 1:
                value: Optional[int] = ctx.price_k[t] * G + ctx.dc * new_peak
            else:
                child_state: ScaledState = (soc_end, g1, G, new_peak)
                worst_child: Optional[int] = None
                for cid in tree.nodes[nid].child_ids:
                    cv = solve_node(cid, t + 1, child_state)
                    if cv is None:
                        worst_child = None
                        break
                    if worst_child is None or cv > worst_child:
                        worst_child = cv
                if worst_child is None:
                    continue
                value = ctx.price_k[t] * G + worst_child

            if best_value is None or value < best_value:
                best_value = value
                best_u = u

        cache[key] = best_value
        if best_u is not None:
            choice_map[key] = best_u
        return best_value

    root_values_scaled: dict[int, int] = {}
    for rid in tree.roots:
        rv = solve_node(rid, 0, initial_state)
        if rv is None:
            raise InfeasibleError(
                "No executable policy exists: at least one information state "
                "has no feasible continuation under all scenario constraints."
            )
        root_values_scaled[rid] = rv

    # ---- reconstruct the policy along the optimal root paths -------------
    policy_action: dict[int, int] = {}

    def reconstruct(nid: int, t: int, st: ScaledState) -> None:
        key = (nid, *st)
        u = choice_map.get(key)
        if u is None:  # pragma: no cover
            raise InfeasibleError(f"internal: no reconstructed action for node {nid}")
        policy_action[nid] = u
        soc, g2, g1, h_peak = st
        G = ctx.g_k[t][u]
        h_win = g2 + g1 + G
        new_peak = h_win if h_peak is None else max(h_peak, h_win)
        next_state: ScaledState = (soc + u, g1, G, new_peak)
        if t < T - 1:
            for cid in tree.nodes[nid].child_ids:
                reconstruct(cid, t + 1, next_state)

    for rid in tree.roots:
        reconstruct(rid, 0, initial_state)

    # ---- exact Fraction simulation for trajectories and bills ------------
    evaluation = simulate_tree_policy(problem, tree, policy_action)
    if evaluation.violations:
        raise InfeasibleError(
            "reconstructed policy failed verification",
            violations=evaluation.violations,
        )

    dp_worst = max(
        Fraction(v, K * K) for v in root_values_scaled.values()
    )
    if dp_worst != evaluation.worst_bill:
        raise RuntimeError(
            f"DP worst bill {dp_worst} != simulated worst bill "
            f"{evaluation.worst_bill} (K={K})"
        )

    id_to_trace = {
        (tr.t, tr.node_id): tr
        for res in evaluation.results.values()
        for tr in res.traces
    }
    action_rows: list[ActionRow] = []
    for t in range(T):
        nids_here = sorted({tree.node_at[t][i] for i in range(len(problem.scenarios))})
        for nid in nids_here:
            node = tree.nodes[nid]
            u = policy_action[nid]
            tr = id_to_trace[(t, nid)]
            action_rows.append(
                ActionRow(
                    t=t,
                    node_id=nid,
                    branch_label=node.label,
                    notice_ids=node.new_notice_ids,
                    member_scenario_ids=tuple(
                        problem.scenarios[i].scenario_id for i in node.member_indices
                    ),
                    action_u=u,
                    action_kind=tr.action_kind,
                    soc_start=tr.soc_start,
                    soc_end=tr.soc_end,
                    grid_draw=tr.grid_draw,
                    group_cap=node.group_cap,
                    floor_required=node.floor_soc_end,
                )
            )

    stats.elapsed_seconds = time.perf_counter() - started
    sol = Solution(
        problem=problem,
        tree=tree,
        action_rows=action_rows,
        policy_action=policy_action,
        scenario_results=evaluation.results,
        worst_bill=evaluation.worst_bill,
        worst_scenario_id=evaluation.worst_scenario_id,
        dp_worst_bill=dp_worst,
        root_values={rid: Fraction(v, K * K) for rid, v in root_values_scaled.items()},
        stats=stats,
    )

    if clairvoyant:
        sol.clairvoyant = solve_clairvoyant(problem)
    return sol


def solve_clairvoyant(problem: Problem) -> dict[str, ClairvoyantResult]:
    """Per-scenario full-foresight optimum (all notices known at t=0)."""
    out: dict[str, ClairvoyantResult] = {}
    for sc in problem.scenarios:
        foresight_notices = tuple(replace(n, arrive_at=0) for n in sc.notices)
        foresight_sc = replace(sc, notices=foresight_notices)
        p2 = replace(problem, scenarios=(foresight_sc,))
        sol = solve(p2, clairvoyant=False)
        result = sol.scenario_results[sc.scenario_id]
        actions_by_t = {row.t: row.action_u for row in sol.action_rows}
        actions = [actions_by_t[t] for t in range(problem.T)]
        out[sc.scenario_id] = ClairvoyantResult(
            scenario_id=sc.scenario_id,
            bill=result.total_bill,
            actions=actions,
            soc_at_end=list(result.soc_at_end),
            grid_draws=list(result.grid_draws),
            demand_charge=result.demand_charge,
            energy_cost=result.energy_cost,
        )
    return out


def evaluate_sequence(problem: Problem, actions: list[int]):
    """Public wrapper around :func:`demand_scheduler.evaluate.simulate_sequence`."""
    from .evaluate import simulate_sequence

    return simulate_sequence(problem, actions)


def evaluate_tree_policy(problem: Problem, action_by_node: dict[int, int]):
    """Public wrapper around :func:`demand_scheduler.evaluate.simulate_tree_policy`."""
    tree = build_tree(problem)
    return simulate_tree_policy(problem, tree, action_by_node)


__all__ = [
    "solve",
    "solve_clairvoyant",
    "evaluate_sequence",
    "evaluate_tree_policy",
]
