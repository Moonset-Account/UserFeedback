"""recovery_drill — account-recovery paper-plan drill planning library.

Public API
----------
Domain model:
    Guardian, ProofRequirement, OutageScenario, Slot, SlotAssignment,
    DrillRequest

Results / planning:
    RosterPlan, ScenarioPlan, DrillPlan, DrillPlanner,
    plan_drill, select_min_cost_roster, solve_outage_scenario

Solver primitives (also usable directly):
    MaxFillResult, MinCostResult, max_fill_assignment,
    min_cost_full_assignment

Errors:
    DrillInputError, RosterInfeasibleError

Reporting / synthetic data:
    format_drill_plan, format_roster, format_scenario,
    build_drill_request, build_simple_request, build_conflict_tie_request

The library uses only the Python 3.11 standard library.
"""

from __future__ import annotations

from .errors import DrillInputError, RosterInfeasibleError
from .model import (
    DrillRequest,
    Guardian,
    OutageScenario,
    ProofRequirement,
    Slot,
    SlotAssignment,
)
from .planner import (
    DrillPlan,
    DrillPlanner,
    RosterPlan,
    ScenarioPlan,
    plan_drill,
    select_min_cost_roster,
    solve_outage_scenario,
)
from .report import format_drill_plan, format_roster, format_scenario
from .solver import (
    MaxFillResult,
    MinCostResult,
    max_fill_assignment,
    min_cost_full_assignment,
)
from .synthetic import (
    PROOF_ADDR,
    PROOF_ID,
    PROOF_KIN,
    build_conflict_tie_request,
    build_drill_request,
    build_simple_request,
)

__version__ = "1.0.0"

__all__ = [
    # model
    "Guardian",
    "ProofRequirement",
    "OutageScenario",
    "Slot",
    "SlotAssignment",
    "DrillRequest",
    # results / planner
    "RosterPlan",
    "ScenarioPlan",
    "DrillPlan",
    "DrillPlanner",
    "plan_drill",
    "select_min_cost_roster",
    "solve_outage_scenario",
    # solver
    "MaxFillResult",
    "MinCostResult",
    "max_fill_assignment",
    "min_cost_full_assignment",
    # errors
    "DrillInputError",
    "RosterInfeasibleError",
    # report / synthetic
    "format_drill_plan",
    "format_roster",
    "format_scenario",
    "build_drill_request",
    "build_simple_request",
    "build_conflict_tie_request",
    "PROOF_ID",
    "PROOF_KIN",
    "PROOF_ADDR",
    "__version__",
]
