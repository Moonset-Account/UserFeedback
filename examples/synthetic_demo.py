#!/usr/bin/env python3
"""Offline synthetic validation report for expr_eval.

Runs curated headline scenarios plus a fresh seeded sweep that cross-checks
the minimax planner against an independent oracle and enumerates every reveal
world.  Uses only the Python standard library and synthetic in-process data.

Run from the workspace root:

    python3 examples/synthetic_demo.py
"""

from __future__ import annotations

import itertools
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from expr_eval import (  # noqa: E402
    AdversarialRevealer,
    Evaluator,
    InputSpec,
    LayerBranch,
    ScriptedRevealer,
    Verdict,
    add,
    input_ref,
)
from tests.test_synthetic_validation import (  # noqa: E402
    enumerate_leaf_paths,
    generate_scenario,
    oracle_minimax,
)
from expr_eval.intervals import ZERO  # noqa: E402


def check(name: str, condition: bool, detail: str = "") -> None:
    marker = "PASS" if condition else "FAIL"
    print(f"  [{marker}] {name}" + (f" -- {detail}" if detail else ""))
    if not condition:
        raise SystemExit(f"demo check failed: {name}")


def curated_scenarios() -> None:
    print("\n== 1. Boundary: threshold == closed upper endpoint -> direct false ==")
    x = InputSpec("x", (0, 10), [LayerBranch((4, 6), cost=1), LayerBranch((6, 8), cost=2)])
    ev = Evaluator([x])
    r = ev.query(input_ref("x"), 10)
    check("t == hi decides FALSE with zero reads",
          r.verdict is Verdict.FALSE and r.cost == 0 and len(r.reads) == 0,
          f"verdict={r.verdict.chinese}, cost={r.cost}")

    print("\n== 2. Single input minimax scores (x > 5) ==")
    plan = Evaluator([x]).plan_next(input_ref("x"), 5)
    scores = [(b.index, str(b.total_worst_cost)) for b in plan.chosen.branches]
    print(f"  plan action={plan.action}, worst_case_cost={plan.worst_case_cost}, "
          f"branch totals={scores}")
    check("worst case is max branch total = 2", plan.worst_case_cost == 2)
    r0 = Evaluator([x]).query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
    r1 = Evaluator([x]).query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [1]}))
    check("branch 0 -> [4,6] crosses 5 and is exhausted -> UNKNOWN, cost 1",
          r0.verdict is Verdict.UNKNOWN and r0.cost == 1)
    check("branch 1 -> [6,8] above 5 -> TRUE, cost 2",
          r1.verdict is Verdict.TRUE and r1.cost == 2)

    print("\n== 3. Two inputs: pick the cheaper worst-case read ==")
    xs = InputSpec("x", (0, 6), [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=50)])
    ys = InputSpec("y", (0, 6), [LayerBranch((0, 4), cost=1), LayerBranch((1, 4), cost=3)])
    expr = add(input_ref("x"), input_ref("y"))
    ev3 = Evaluator([xs, ys])
    p3 = ev3.plan_next(expr, 10)
    print(f"  ranked actions: {[(a.input_id, str(a.worst_case_cost)) for a in p3.actions]}")
    check("planner chooses y with worst cost 3", p3.action == "y" and p3.worst_case_cost == 3)
    adv = AdversarialRevealer(ev3.planner, expr, 10, ev3.paths_map)
    ra = ev3.query(expr, 10, revealer=adv)
    check("adversarial run attains planned worst cost 3 and decides false at sum hi=10",
          ra.cost == 3 == ra.planned_worst_case_cost and ra.verdict is Verdict.FALSE,
          f"cost={ra.cost}, verdict={ra.verdict.chinese}")

    print("\n== 4. Adaptive nested refinement + interleaved reads ==")
    xn = InputSpec("x", (0, 6), [LayerBranch(
        (0, 5), cost=1,
        children=[LayerBranch((0, 4), cost=100), LayerBranch((4, 5), cost=1)],
    )])
    yn = InputSpec("y", (0, 6), [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=1)])
    expr4 = add(input_ref("x"), input_ref("y"))
    ev4 = Evaluator([xn, yn])
    scripted = ev4.query(
        expr4, 10,
        revealer=ScriptedRevealer({"x": [0, 1], "y": [1]}),
    )
    seq = [(q.input_id, q.branch_index) for q in scripted.reads]
    print(f"  scripted read sequence: {seq}; final interval={scripted.interval}; "
          f"verdict={scripted.verdict.chinese}; cost={scripted.cost}")
    check("sequence x(root->0), x(child->1), y(1) as planned",
          seq == [("x", 0), ("x", 1), ("y", 1)] and scripted.cost == 3
          and scripted.verdict is Verdict.UNKNOWN)
    ev4b = Evaluator([xn, yn])
    adv4 = AdversarialRevealer(ev4b.planner, expr4, 10, ev4b.paths_map)
    ra4 = ev4b.query(expr4, 10, revealer=adv4)
    print(f"  adversarial sequence: "
          f"{[(q.input_id, q.branch_index, str(q.cost)) for q in ra4.reads]}; "
          f"cost={ra4.cost} == planned {ra4.planned_worst_case_cost}; "
          f"verdict={ra4.verdict.chinese}")
    check("adversarial worst path costs 101 and ends false at sum upper endpoint 10",
          ra4.cost == 101 == ra4.planned_worst_case_cost
          and ra4.verdict is Verdict.FALSE)

    print("\n== 5. Cross-query reuse of saved layers ==")
    ev5 = Evaluator([x])
    q1 = ev5.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
    q2 = ev5.query(input_ref("x"), 6)  # threshold == saved interval upper [4,6]
    check("second query reuses [4,6] and decides false at t=6 with no reads",
          q1.cost == 1 and q2.cost == 0 and q2.verdict is Verdict.FALSE
          and ev5.total_cost == 1,
          f"paths={ev5.paths_map()}, total_spent={ev5.total_cost}")


def synthetic_sweep(seed_count: int = 24) -> None:
    print(f"\n== 6. Seeded synthetic sweep ({seed_count} fresh graphs, "
          f"exhaustive reveal worlds + oracle) ==")
    total_worlds = 0
    for seed in range(seed_count):
        specs, expr, threshold = generate_scenario(20000 + seed)
        planner = Evaluator(specs).planner
        plan = planner.plan(expr, threshold)
        oracle_w, oracle_action = oracle_minimax(specs, expr, threshold)
        assert plan.worst_case_cost == oracle_w, (seed, plan.worst_case_cost, oracle_w)
        assert plan.action == oracle_action, (seed, plan.action, oracle_action)

        relevant = collect_ids(expr)
        scripts = {iid: enumerate_leaf_paths(spec_by_id(specs, iid)) for iid in relevant}
        worlds = list(itertools.product(*(scripts[iid] for iid in relevant)))
        total_worlds += len(worlds)
        max_cost = ZERO
        for combo in worlds:
            script = {iid: list(path) for iid, path in zip(relevant, combo)}
            result = Evaluator(specs).query(
                expr, threshold, revealer=ScriptedRevealer(script)
            )
            assert result.cost == sum((r.cost for r in result.reads), ZERO)
            max_cost = max(max_cost, result.cost)
        assert max_cost == plan.worst_case_cost, (seed, max_cost, plan.worst_case_cost)

        adv_ev = Evaluator(specs)
        adv = AdversarialRevealer(adv_ev.planner, expr, threshold, adv_ev.paths_map)
        adv_result = adv_ev.query(expr, threshold, revealer=adv)
        assert adv_result.cost == plan.worst_case_cost, seed

    print(f"  checked {seed_count} graphs and {total_worlds} exhaustive worlds; "
          f"oracle, world-max and adversarial costs all match the planner.")
    check("synthetic sweep invariants", True, f"{seed_count} graphs / {total_worlds} worlds")


def collect_ids(expr):
    from expr_eval import collect_input_ids

    return collect_input_ids(expr)


def spec_by_id(specs, iid):
    return next(s for s in specs if s.id == iid)


def main() -> int:
    print("expr_eval synthetic validation report (Python standard library only)")
    curated_scenarios()
    synthetic_sweep()
    print("\nALL DEMO CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
