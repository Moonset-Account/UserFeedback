#!/usr/bin/env python3
"""Runnable quickstart matching the README public-API examples.

Executed directly for verification:  python3 examples/quickstart.py
"""

from __future__ import annotations

import pathlib
import sys
from fractions import Fraction

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from expr_eval import (  # noqa: E402
    Evaluator,
    InputSpec,
    LayerBranch,
    MinimaxPlanner,
    ScriptedRevealer,
    Verdict,
    add,
    gt,
    input_ref,
    min_expr,
    constant,
)

x = InputSpec(
    "x", (0, 10),
    [LayerBranch((4, 6), cost=1), LayerBranch((6, 8), cost=2)],
)

# 1) Planning at the initial layer: unique action x, worst total cost 2.
plan = Evaluator([x]).plan_next(input_ref("x"), 5)
assert plan.action == "x"
assert plan.worst_case_cost == Fraction(2)
assert [(b.index, b.total_worst_cost) for b in plan.chosen.branches] == [
    (0, Fraction(1)),
    (1, Fraction(2)),
]
print("plan:", plan.action, plan.worst_case_cost,
      [(b.index, str(b.total_worst_cost)) for b in plan.chosen.branches])

# 2) Execute one query with a scripted actual branch (index 1 -> [6,8] > 5).
ev = Evaluator([x])
result = ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [1]}))
assert result.verdict is Verdict.TRUE and result.boolean is True
assert result.cost == Fraction(2) and len(result.reads) == 1
print("query branch1:", result.verdict.chinese, result.cost, result.interval)

# 3) Boundary: threshold == initial upper endpoint 10 -> false, zero reads.
boundary = Evaluator([x]).query(input_ref("x"), 10)
assert boundary.verdict is Verdict.FALSE and boundary.cost == 0 and not boundary.reads
print("boundary t == hi:", boundary.verdict.chinese)

# 4) Expression with addition, minimum and a shared input; build the query node.
expr = add(input_ref("x"), min_expr(input_ref("x"), constant(0)))
query_node = gt(expr, Fraction("1/2"))
assert query_node.threshold == Fraction(1, 2)
print("query node:", query_node)

# 5) Two-input ranked minimax choice: the cheap, safe y wins (W=3 vs x W=53).
xa = InputSpec(
    "x", (0, 6),
    [LayerBranch((0, 4), cost=1), LayerBranch((5, 6), cost=50)],
)
ya = InputSpec(
    "y", (0, 6),
    [LayerBranch((0, 4), cost=1), LayerBranch((1, 4), cost=3)],
)
expr2 = add(input_ref("x"), input_ref("y"))
ranked = MinimaxPlanner([xa, ya]).plan(expr2, 10).actions
print("ranked actions:", [(a.input_id, str(a.worst_case_cost)) for a in ranked])
assert [a.input_id for a in ranked] == ["y", "x"]
assert ranked[0].worst_case_cost == Fraction(3)
assert ranked[1].worst_case_cost == Fraction(53)

# 6) Cross-query reuse on a fresh evaluator:
#    q1 reads x branch 0 -> saved [4,6]; q2 threshold 6 equals that upper end.
ev_reuse = Evaluator([x])
q1 = ev_reuse.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [0]}))
q2 = ev_reuse.query(input_ref("x"), 6)
assert q1.cost == Fraction(1) and q1.verdict is Verdict.UNKNOWN
assert q2.cost == 0 and not q2.reads and q2.verdict is Verdict.FALSE
assert ev_reuse.total_cost == Fraction(1)
print("reuse:", q1.verdict.chinese, q1.cost, "->", q2.verdict.chinese,
      q2.cost, "paths=", ev_reuse.paths_map())

print("QUICKSTART OK")
