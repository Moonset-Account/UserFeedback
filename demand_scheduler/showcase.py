"""The required "each scenario has a cheaper foresight plan, but the duty
system cannot choose the side in advance" worked example.

The instance is small enough to inspect by hand (7 sampling segments, 2
possible notification trajectories).  In *both* worlds the curtailment notice
is only published at boundary 1, i.e. **after** the segment-0 charge action has
already been executed under the empty information state::

    segment:        t0      t1   t2   t3   t4   t5   t6
    load:           5       4    10   9    10   9    9
    price:          0.30    0.20 0.70 0.90 0.90 1.30 1.30
    pre-draws g_-2=12, g_-1=8 ; demand price = 10

    world_a: notice NA@boundary1 -> curtailment t2..t4, grid cap 8
             (early/mid cut; its foresight optimum wants u0 = +2)
    world_b: notice NB@boundary1 -> curtailment t5..t6, grid cap 5
             (late cut, tight; its foresight optimum wants u0 = +4)

Battery: 14 discrete steps, initial SOC 2, charge rate 4, discharge rate 7,
charge/discharge efficiency 0.90.

The exact minimax tree DP chooses the shared segment-0 action ``u0 = +3``
(the crossing compromise).  Under that single common prefix:

* world_a pays ~139.02 while its own full-foresight plan pays ~136.16;
* world_b pays ~141.14 while its own full-foresight plan pays ~138.44.

Thus *every* scenario has a cheaper clairvoyant plan, but no executable
non-anticipative policy can pick either side's prefix in advance.  Running
either side's foresight sequence open-loop in the other world violates the
curtailment caps (and/or is more expensive), which
:func:`compute_showcase_check` verifies.

The normal-scenario maintenance-floor requirement is exercised separately in
``tests/test_curtailment_boundaries.py`` and in the 8-scenario scale test.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from .engine import evaluate_sequence, solve, solve_clairvoyant
from .model import BatterySpec, Scenario, make_notice, make_problem
from .solution import Solution


def build_showcase_problem():
    """Construct the canonical conflict instance (numbers are synthetic)."""
    T = 7
    loads = [5, 4, 10, 9, 10, 9, 9]
    prices = ["0.30", "0.20", "0.70", "0.90", "0.90", "1.30", "1.30"]

    battery = BatterySpec(
        capacity_steps=14,
        initial_soc=2,
        charge_rate_steps=4,
        discharge_rate_steps=7,
        soc_step_kwh=1,
        charge_efficiency=Fraction("0.9"),
        discharge_efficiency=Fraction("0.9"),
    )

    notice_a = make_notice(
        "NA-early",
        arrive_at=1,          # published at the boundary before segment 1
        start=2, end=4,       # early/mid curtailment on segments 2,3,4
        grid_cap=8,
    )
    world_a = Scenario(
        scenario_id="world_a", kind="curtailment", notices=(notice_a,)
    )

    notice_b = make_notice(
        "NB-late",
        arrive_at=1,          # same boundary in the alternative world
        start=5, end=6,       # late evening curtailment on segments 5,6
        grid_cap=5,
    )
    world_b = Scenario(
        scenario_id="world_b", kind="curtailment", notices=(notice_b,)
    )

    problem = make_problem(
        loads=loads,
        prices=prices,
        battery=battery,
        scenarios=(world_a, world_b),
        # Existing meter draws of the two segments before the horizon.
        pre_draws=[12, 8],
        demand_price="10",
        segment_hours=1,
    )
    return problem


def compute_showcase_check(sol: Solution) -> dict[str, Any]:
    """Compare the robust policy against per-scenario clairvoyant plans and
    evaluate naive side-picking.  Returns a JSON-friendly check dict."""
    problem = sol.problem
    clair = sol.clairvoyant or solve_clairvoyant(problem)

    def scenario_index(sid: str) -> int:
        return next(i for i, s in enumerate(problem.scenarios)
                    if s.scenario_id == sid)

    gaps: dict[str, dict[str, Any]] = {}
    for sid, c in clair.items():
        robust_bill = sol.scenario_results[sid].total_bill
        gap = robust_bill - c.bill
        idx = scenario_index(sid)
        robust_actions = [
            sol.policy_action[sol.tree.node_at[t][idx]] for t in range(problem.T)
        ]
        gaps[sid] = {
            "clairvoyant_bill_exact": str(c.bill),
            "clairvoyant_bill": float(c.bill),
            "robust_scenario_bill_exact": str(robust_bill),
            "robust_scenario_bill": float(robust_bill),
            "gap_exact": str(gap),
            "gap": float(gap),
            "clairvoyant_actions": list(c.actions),
            "robust_actions_for_this_scenario": robust_actions,
        }

    # Segments where all worlds share one tree node but clairvoyant plans
    # choose different actions -> the common prefix cannot realise both.
    conflict_segments: list[dict[str, Any]] = []
    for t in range(problem.T):
        node_ids = {sol.tree.node_at[t][i] for i in range(len(problem.scenarios))}
        clair_actions = {
            sc.scenario_id: clair[sc.scenario_id].actions[t]
            for sc in problem.scenarios
        }
        if len(node_ids) == 1 and len(set(clair_actions.values())) > 1:
            conflict_segments.append(
                {
                    "t": t,
                    "shared_node_id": next(iter(node_ids)),
                    "clairvoyant_actions": clair_actions,
                    "robust_shared_action": sol.policy_action[next(iter(node_ids))],
                }
            )

    # Naive strategy: believe one side's foresight plan and run that exact
    # open-loop sequence in every world (no branching on later notices).
    naive: dict[str, Any] = {}
    for sid, c in clair.items():
        ev = evaluate_sequence(problem, c.actions)
        naive[sid] = {
            "guessed_side": sid,
            "worst_bill": float(ev.worst_bill),
            "worst_scenario": ev.worst_scenario_id,
            "all_feasible": ev.feasible,
            "violation_count": len(ev.violations),
            "bills": {k: float(v.total_bill) for k, v in ev.results.items()},
            "violations": ev.violations[:8],
        }

    robust_worst = float(sol.worst_bill)
    all_gaps_positive = all(
        Fraction(g["gap_exact"]) > 0 for g in gaps.values()
    )
    return {
        "robust_worst_bill": robust_worst,
        "worst_scenario_id": sol.worst_scenario_id,
        "per_scenario_gap": gaps,
        "common_prefix_conflict_segments": conflict_segments,
        "naive_side_picking": naive,
        "all_scenarios_have_cheaper_clairvoyant": all_gaps_positive,
        "conflict_exists": len(conflict_segments) > 0,
        "robust_beats_every_naive_pick": all(
            (not n["all_feasible"]) or n["worst_bill"] >= robust_worst - 1e-9
            for n in naive.values()
        ),
    }


def run_showcase(*, print_report: bool = True) -> Solution:
    """Build the canonical example, solve with clairvoyant comparison and
    attach :func:`compute_showcase_check` results to the solution."""
    problem = build_showcase_problem()
    sol = solve(problem, clairvoyant=True)
    sol.showcase_check = compute_showcase_check(sol)
    if print_report:
        print(sol.render_report())
        print("\n===== 选边核对（showcase check）=====")
        import json
        print(json.dumps(sol.showcase_check, ensure_ascii=False, indent=2, default=str))
    return sol


if __name__ == "__main__":
    run_showcase()
