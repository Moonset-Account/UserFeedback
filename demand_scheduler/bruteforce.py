"""Independent brute-force checker for tiny instances.

Enumerates every assignment of discrete actions to every information node and
evaluates the resulting tree policy with the same simulator used by the solver.
The memoised DP in :mod:`demand_scheduler.engine` must agree with this optimum
on small problems (see ``tests/test_engine_tiny_bruteforce.py``).

This is a verification tool, not the production solver: the product of action
choices grows exponentially with the number of tree nodes.
"""

from __future__ import annotations

from itertools import product
from fractions import Fraction

from .engine import evaluate_tree_policy
from .model import Problem
from .tree import build_tree


def brute_force_optimum(
    problem: Problem,
    *,
    max_assignments: int = 200_000,
) -> tuple[Fraction | None, dict[int, int] | None, int]:
    """Exhaustively search node action assignments.

    Returns ``(best_worst_bill, best_assignment, assignments_checked)``.
    Infeasible assignments (SOC/rate/cap/floor violations) are skipped.  If the
    search space exceeds ``max_assignments`` the search stops early and returns
    the best feasible assignment found so far together with the count; callers
    should only use this on genuinely tiny instances.
    """
    tree = build_tree(problem)
    b = problem.battery
    universe = list(range(-b.discharge_rate_steps, b.charge_rate_steps + 1))

    best_bill: Fraction | None = None
    best_assign: dict[int, int] | None = None
    checked = 0
    truncated = False

    for combo in product(universe, repeat=len(tree.nodes)):
        checked += 1
        if checked > max_assignments:
            truncated = True
            break
        assignment = {nid: u for nid, u in enumerate(combo)}
        evaluation = evaluate_tree_policy(problem, assignment)
        if not evaluation.feasible:
            continue
        if best_bill is None or evaluation.worst_bill < best_bill:
            best_bill = evaluation.worst_bill
            best_assign = dict(assignment)
            # Upper bound shortcut: cannot beat... no safe shortcut without
            # lower bounds; keep enumerating for the exact optimum.

    if truncated and best_bill is None:
        return None, None, checked
    return best_bill, best_assign, checked
