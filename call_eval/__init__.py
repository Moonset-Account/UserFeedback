"""call_eval — exact offline evaluation of duty call / escalation plans.

Public entry points::

    from call_eval import (
        Scenario, Plan, Round, BackupTrigger, Switch, Member, DelayDistribution,
        evaluate, evaluate_plan, compare_plans, simulate_world,
        load_spec, spec_from_dict,
    )

See README.md for the full semantics and examples.
"""

from __future__ import annotations

from .engine import (
    Comparison,
    EvaluationResult,
    build_scenario,
    compare_plans,
    evaluate,
    evaluate_dp,
    evaluate_exhaustive,
    evaluate_plan,
    has_valid_role_pair,
    simulate_world,
)
from .io import Spec, load_spec, plan_from_dict, spec_from_dict
from .model import (
    ROLE_PRIMARY,
    ROLE_REVIEWER,
    BackupTrigger,
    CallTarget,
    DelayDistribution,
    Member,
    Plan,
    Round,
    Scenario,
    Switch,
    as_fraction,
)
from .scenarios import DEMO_SPEC, demo_comparison, demo_spec, demo_text

__version__ = "1.0.0"

__all__ = [
    # model
    "ROLE_PRIMARY",
    "ROLE_REVIEWER",
    "as_fraction",
    "DelayDistribution",
    "Member",
    "CallTarget",
    "Switch",
    "BackupTrigger",
    "Round",
    "Plan",
    "Scenario",
    "Spec",
    # engine
    "EvaluationResult",
    "Comparison",
    "simulate_world",
    "has_valid_role_pair",
    "evaluate_exhaustive",
    "evaluate_dp",
    "evaluate",
    "evaluate_plan",
    "build_scenario",
    "compare_plans",
    # io
    "load_spec",
    "spec_from_dict",
    "plan_from_dict",
    # built-in synthetic demo
    "DEMO_SPEC",
    "demo_spec",
    "demo_comparison",
    "demo_text",
    "__version__",
]
