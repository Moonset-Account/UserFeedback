"""End-to-end demonstration of the elimination planner.

Run from anywhere with::

    python3 -I scripts/demo.py

The first two scenarios are positive checks; the last two show the
negative-coefficient cancellation that defeats count-only order heuristics.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from elimplanner import (
    Factor,
    InfeasibleBudget,
    describe,
    execute,
    min_degree_order,
    min_fill_order,
    plan,
)

TWO = [0, 1]


def section(title):
    print()
    print("=" * len(title))
    print(title)
    print("=" * len(title))


section("Scenario 1: chain a-b-c, query keeps a")
dom = {"a": TWO, "b": TWO, "c": TWO}
factors = {
    "ab": Factor(("a", "b"), {(0, 0): 2, (1, 1): 3}),
    "bc": Factor(("b", "c"), {(0, 0): 5, (1, 1): 7}),
}
print(describe(execute(dom, factors, ["a"], ["c", "b"])))
print("\noptimal plan:")
print(describe(plan(dom, factors, ["a"])))

section("Scenario 2: diamond a-b-c-d, empty query (partition function)")
factors = {
    "ab": Factor(("a", "b"), {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 4}),
    "bc": Factor(("b", "c"), {(0, 0): -1, (0, 1): 2, (1, 0): 5, (1, 1): 1}),
    "cd": Factor(("c", "d"), {(0, 0): 2, (0, 1): -3, (1, 0): 1, (1, 1): 4}),
    "da": Factor(("d", "a"), {(0, 0): 1, (0, 1): 2, (1, 0): 2, (1, 1): -1}),
}
dom = {v: TWO for v in "abcd"}
print("min-fill order:   ", min_fill_order(dom, factors, []))
print("min-degree order: ", min_degree_order(dom, factors, []))
print(describe(plan(dom, factors, [])))

section("Scenario 3: cancellation counterexample (chain a-b-c-d, query a,d)")
factors = {
    "ab": Factor(("a", "b"), {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 4}),
    "bc": Factor(("b", "c"), {(0, 0): 1, (0, 1): 1, (1, 0): 1, (1, 1): -1}),
    "cd": Factor(("c", "d"), {(0, 0): 1, (0, 1): -1, (1, 0): 1, (1, 1): 1}),
}
dom = {v: TWO for v in "abcd"}
query = ["a", "d"]
print("min-fill picks:  ", min_fill_order(dom, factors, query))
print("min-degree picks:", min_degree_order(dom, factors, query))
print("\ncount-only heuristic order b,c:")
print(describe(execute(dom, factors, query, ["b", "c"])))
print("\nplanner order c,b (smaller intermediate after cancellation):")
print(describe(plan(dom, factors, query)))
print("\nbudget 12 still fits; budget 10 cannot:")
print(describe(plan(dom, factors, query, peak_budget=12)))
try:
    plan(dom, factors, query, peak_budget=10)
except InfeasibleBudget as exc:
    print("  " + str(exc))
