"""Execute and verify an action table / open-loop sequence.

The evaluator is the single place that turns a node->action assignment into
per-scenario trajectories and bills.  The DP solver uses it for the final
reconstruction; the brute-force cross-check and the "pick one side" naive
comparison use it too.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping, Sequence

from .demand import window_reports
from .model import (
    Problem,
    Scenario,
    action_violations,
    grid_draw_for_u,
)
from .solution import ScenarioResult, SegmentTrace
from .tree import InfoTree


@dataclass
class Evaluation:
    results: dict[str, ScenarioResult]
    violations: list[dict[str, object]] = field(default_factory=list)
    worst_bill: Fraction = Fraction(0)
    worst_scenario_id: str = ""

    @property
    def feasible(self) -> bool:
        return not self.violations and all(r.feasible for r in self.results.values())


def _kind_of(u: int) -> str:
    return "charge" if u > 0 else "discharge" if u < 0 else "idle"


def simulate_tree_policy(
    problem: Problem,
    tree: InfoTree,
    action_by_node: Mapping[int, int],
) -> Evaluation:
    """Simulate a complete notification-branched policy.

    ``action_by_node`` maps every reachable :class:`InfoNode` id to the shared
    discrete action ``u`` for its depth segment.
    """
    results: dict[str, ScenarioResult] = {}
    violations: list[dict[str, object]] = []

    for i, sc in enumerate(problem.scenarios):
        b = problem.battery
        soc = b.initial_soc
        h2, h1 = problem.pre_draws[0], problem.pre_draws[1]
        peak: Fraction | None = None
        energy_cost = Fraction(0)
        traces: list[SegmentTrace] = []
        grid_draws: list[Fraction] = []
        soc_end_list: list[int] = []
        scenario_violations: list[str] = []
        peak_end = 0

        for t in range(problem.T):
            nid = tree.node_at[t][i]
            node = tree.nodes[nid]
            if nid not in action_by_node:
                msg = f"scenario {sc.scenario_id} t={t}: no action for node {nid}"
                violations.append({"scenario": sc.scenario_id, "t": t, "errors": [msg]})
                scenario_violations.append(msg)
                break
            u = int(action_by_node[nid])

            personal_cap = sc.active_cap(t)
            errs = action_violations(
                problem, t, soc, u, personal_cap, node.floor_soc_end
            )
            # The node action is shared by all member worlds; the tree's
            # group_cap is the tightest of their physical caps and must also
            # hold (defence in depth for unusual notice timing).
            if node.group_cap is not None:
                errs.extend(action_violations(problem, t, soc, u, node.group_cap))
            if errs:
                scenario_violations.extend(errs)
                violations.append(
                    {"scenario": sc.scenario_id, "t": t, "node": nid, "errors": errs}
                )

            g = grid_draw_for_u(problem.loads[t], b, u)
            soc_end = soc + u
            reports = window_reports(
                grid_draws=grid_draws + [g], pre_draws=problem.pre_draws
            )
            wr = reports[t]  # window ending exactly at t
            wavg = wr.average
            if peak is None or wavg > peak:
                peak = wavg
                peak_end = t
            cost = problem.prices[t] * g
            energy_cost += cost

            traces.append(
                SegmentTrace(
                    t=t,
                    node_id=nid,
                    branch_label=node.label,
                    action_u=u,
                    action_kind=_kind_of(u),
                    soc_start=soc,
                    soc_end=soc_end,
                    grid_draw=g,
                    energy_cost=cost,
                    window_average=wavg,
                    window_indices=wr.indices,
                    peak_demand_mean=peak if peak is not None else wavg,
                    scenario_cap=personal_cap,
                    floor_required=node.floor_soc_end,
                )
            )
            grid_draws.append(g)
            soc_end_list.append(soc_end)
            soc = soc_end
            h2, h1 = h1, g

        peak_mean = peak if peak is not None else Fraction(0)
        demand_charge = problem.demand_rate * peak_mean
        total = energy_cost + demand_charge
        results[sc.scenario_id] = ScenarioResult(
            scenario_id=sc.scenario_id,
            kind=sc.kind,
            feasible=not scenario_violations,
            traces=traces,
            grid_draws=grid_draws,
            soc_at_end=soc_end_list,
            energy_cost=energy_cost,
            demand_peak_mean=peak_mean,
            demand_peak_power_kw=peak_mean / problem.segment_hours,
            demand_charge=demand_charge,
            total_bill=total,
            peak_window_end=peak_end,
            violations=scenario_violations,
        )

    worst_sid = max(results, key=lambda sid: results[sid].total_bill)
    worst = results[worst_sid].total_bill
    return Evaluation(results=results, violations=violations, worst_bill=worst,
                       worst_scenario_id=worst_sid)


def simulate_sequence(
    problem: Problem, actions: Sequence[int]
) -> Evaluation:
    """Evaluate one open-loop action sequence applied identically in all worlds.

    This models an operator who "picks one side" (e.g. follows the clairvoyant
    plan of a single guessed scenario) and never branches on notifications.
    """
    if len(actions) != problem.T:
        raise ValueError(f"actions length {len(actions)} != horizon {problem.T}")
    # Build a trivial tree only to reuse the trace machinery? Simpler to run
    # the per-scenario loop directly.
    results: dict[str, ScenarioResult] = {}
    violations: list[dict[str, object]] = []

    for sc in problem.scenarios:
        b = problem.battery
        soc = b.initial_soc
        h2, h1 = problem.pre_draws[0], problem.pre_draws[1]
        peak: Fraction | None = None
        energy_cost = Fraction(0)
        traces: list[SegmentTrace] = []
        grid_draws: list[Fraction] = []
        soc_end_list: list[int] = []
        sc_violations: list[str] = []
        peak_end = 0
        normal_floor = (
            problem.maintenance_min_soc
            if sc.kind == "normal" and problem.maintenance_end is not None
            else None
        )

        for t, u in enumerate(actions):
            u = int(u)
            personal_cap = sc.active_cap(t)
            floor = normal_floor if t == problem.maintenance_end else None
            errs = action_violations(problem, t, soc, u, personal_cap, floor)
            if errs:
                sc_violations.extend(errs)
                violations.append(
                    {"scenario": sc.scenario_id, "t": t, "errors": errs}
                )
            g = grid_draw_for_u(problem.loads[t], b, u)
            soc_end = soc + u
            reports = window_reports(grid_draws=grid_draws + [g],
                                     pre_draws=problem.pre_draws)
            wr = reports[t]
            if peak is None or wr.average > peak:
                peak = wr.average
                peak_end = t
            energy_cost += problem.prices[t] * g
            traces.append(
                SegmentTrace(
                    t=t, node_id=-1, branch_label="open-loop sequence",
                    action_u=u, action_kind=_kind_of(u),
                    soc_start=soc, soc_end=soc_end, grid_draw=g,
                    energy_cost=problem.prices[t] * g,
                    window_average=wr.average, window_indices=wr.indices,
                    peak_demand_mean=peak if peak is not None else wr.average,
                    scenario_cap=personal_cap, floor_required=floor,
                )
            )
            grid_draws.append(g)
            soc_end_list.append(soc_end)
            soc = soc_end
            h2, h1 = h1, g

        peak_mean = peak if peak is not None else Fraction(0)
        results[sc.scenario_id] = ScenarioResult(
            scenario_id=sc.scenario_id, kind=sc.kind,
            feasible=not sc_violations, traces=traces, grid_draws=grid_draws,
            soc_at_end=soc_end_list, energy_cost=energy_cost,
            demand_peak_mean=peak_mean,
            demand_peak_power_kw=peak_mean / problem.segment_hours,
            demand_charge=problem.demand_rate * peak_mean,
            total_bill=energy_cost + problem.demand_rate * peak_mean,
            peak_window_end=peak_end, violations=sc_violations,
        )

    worst_sid = max(results, key=lambda sid: results[sid].total_bill)
    return Evaluation(results=results, violations=violations,
                      worst_bill=results[worst_sid].total_bill,
                      worst_scenario_id=worst_sid)
