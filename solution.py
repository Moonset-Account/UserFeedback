"""Convenience top-level facade for the call_eval offline evaluation library.

The canonical package is :mod:`call_eval`; this module re-exports the public
API so that ``import solution`` and ``python3 solution.py`` also work from
the workspace root.
"""

from __future__ import annotations

from call_eval import (  # noqa: F401
    DEMO_SPEC,
    ROLE_PRIMARY,
    ROLE_REVIEWER,
    BackupTrigger,
    CallTarget,
    Comparison,
    DelayDistribution,
    EvaluationResult,
    Member,
    Plan,
    Round,
    Scenario,
    Spec,
    Switch,
    as_fraction,
    build_scenario,
    compare_plans,
    demo_comparison,
    demo_spec,
    demo_text,
    evaluate,
    evaluate_dp,
    evaluate_exhaustive,
    evaluate_plan,
    has_valid_role_pair,
    load_spec,
    plan_from_dict,
    spec_from_dict,
    simulate_world,
)

__all__ = [
    "DEMO_SPEC", "ROLE_PRIMARY", "ROLE_REVIEWER",
    "BackupTrigger", "CallTarget", "Comparison", "DelayDistribution",
    "EvaluationResult", "Member", "Plan", "Round", "Scenario", "Spec",
    "Switch", "as_fraction", "build_scenario", "compare_plans",
    "demo_comparison", "demo_spec", "demo_text", "evaluate",
    "evaluate_dp", "evaluate_exhaustive", "evaluate_plan",
    "has_valid_role_pair", "load_spec", "plan_from_dict",
    "spec_from_dict", "simulate_world",
]


if __name__ == "__main__":
    print(demo_text())
