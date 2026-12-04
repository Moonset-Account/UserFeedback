"""Exhaustive small-chain planner.

The search enumerates every parenthesization, every per-node child evaluation
order, every kernel/layout-triple choice and every resulting copy placement,
compiles each candidate to an exact buffer trajectory, and selects the plan
that is feasible under ``memory_cap`` and lexicographically minimizes

1. the given total cost (weighted multiply-adds + copied elements);
2. peak memory;
3. a deterministic canonical candidate key (final tie break).

The chain is deliberately "small": the enumeration is exact rather than
heuristic, and every returned number is produced by the same segment replay
that the memory table exposes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from .chain import (
    SplitTree,
    TreeChoice,
    expand_choices,
    iter_all_choices,
)
from .compile import compile_choice
from .model import PlanRequest
from .result import NoFeasiblePlanError, Plan, PlanResult


def evaluate_choice(request: PlanRequest, choice: TreeChoice) -> Plan:
    """Compile and evaluate one concrete choice (feasibility vs the cap)."""
    return compile_choice(request, choice)


def _better(candidate: Plan, best: Optional[Plan]) -> bool:
    if best is None:
        return True
    return (candidate.cost, candidate.peak_memory, candidate.candidate_key) < (
        best.cost,
        best.peak_memory,
        best.candidate_key,
    )


def find_plan(request: PlanRequest) -> PlanResult:
    """Find the lexicographically optimal feasible plan for ``request``."""
    best_feasible: Optional[Plan] = None
    evaluated = 0
    feasible_count = 0
    truncated = False
    min_peak_all: Optional[int] = None
    min_cost_all: Optional[float] = None

    for choice in iter_all_choices(request):
        evaluated += 1
        if request.max_candidates is not None and evaluated > request.max_candidates:
            truncated = True
            break
        plan = compile_choice(request, choice)
        min_peak_all = plan.peak_memory if min_peak_all is None else min(min_peak_all, plan.peak_memory)
        min_cost_all = plan.cost if min_cost_all is None else min(min_cost_all, plan.cost)
        if plan.feasible:
            feasible_count += 1
            if _better(plan, best_feasible):
                best_feasible = plan

    if best_feasible is not None:
        status = "optimal"
        diagnostics = (
            f"evaluated {evaluated} candidates; {feasible_count} feasible; "
            f"best cost={best_feasible.cost:g}, peak={best_feasible.peak_memory}"
        )
        return PlanResult(
            status=status,
            plan=best_feasible,
            evaluated=evaluated,
            feasible_count=feasible_count,
            candidates_truncated=truncated,
            min_peak_all=min_peak_all,
            min_cost_all=min_cost_all,
            diagnostics=diagnostics,
        )

    cap = request.memory_cap
    cap_text = "unlimited" if cap is None else str(cap)
    if cap is None:
        # With no cap every compiled candidate is feasible; this is defensive.
        diagnostics = f"no plan produced while evaluating {evaluated} candidates"
    else:
        diagnostics = (
            f"no plan fits memory cap {cap_text} elements after evaluating "
            f"{evaluated} candidates ({feasible_count} feasible). "
            f"Minimum achievable peak across all enumerated plans: "
            f"{min_peak_all}; minimum unconstrained cost: {min_cost_all:g}."
        )
    return PlanResult(
        status="infeasible",
        plan=None,
        evaluated=evaluated,
        feasible_count=feasible_count,
        candidates_truncated=truncated,
        min_peak_all=min_peak_all,
        min_cost_all=min_cost_all,
        diagnostics=diagnostics,
    )


def plan_chain(request: PlanRequest) -> Plan:
    """Like :func:`find_plan` but raise :class:`NoFeasiblePlanError` if none."""
    result = find_plan(request)
    return result.require()


def plans_for_split_tree(request: PlanRequest, tree: SplitTree) -> List[Plan]:
    """Compile every execution decision compatible with one parenthesization.

    Returns all plans (including cap-violating ones), sorted by
    ``(cost, peak, candidate_key)``.
    """
    plans = [compile_choice(request, choice) for choice in expand_choices(request, tree)]
    plans.sort(key=lambda p: (p.cost, p.peak_memory, p.candidate_key))
    return plans


def best_for_split_tree(
    request: PlanRequest,
    tree: SplitTree,
) -> Tuple[Optional[Plan], Optional[Plan]]:
    """Return ``(best_feasible, best_overall)`` for a fixed parenthesization.

    ``best_feasible`` is ``None`` when every schedule/layout choice for this
    tree violates the cap; ``best_overall`` is the cheapest-then-lowest-peak
    plan ignoring the cap (useful to demonstrate that a MAC-optimal tree is
    memory-infeasible).
    """
    plans = plans_for_split_tree(request, tree)
    best_overall = plans[0] if plans else None
    feasible = [p for p in plans if p.feasible]
    best_feasible = feasible[0] if feasible else None
    return best_feasible, best_overall


def enumerate_plans(request: PlanRequest) -> List[Plan]:
    """Exhaustively compile every candidate, sorted by objective."""
    plans = [compile_choice(request, choice) for choice in iter_all_choices(request)]
    plans.sort(key=lambda p: (p.cost, p.peak_memory, p.candidate_key))
    return plans
