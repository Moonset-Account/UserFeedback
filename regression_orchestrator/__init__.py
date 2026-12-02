"""Pure offline regression orchestration for the synthetic terminal workbench.

Public entry points:

* :func:`plan_regression` -- exact fastest stateful order and step evidence.
* :func:`execute_sequence` -- replay an explicit action/case sequence.
* :func:`naive_case_serial` -- fixed-order baseline used in the residue sample.
* :func:`normalize_payload` / :class:`~regression_orchestrator.model.InputValidationError`
  -- input validation and error types.
"""

from .model import (
    MAX_CASES,
    MAX_TRAJECTORY_STEPS,
    InputValidationError,
    OrchestratorError,
    PlanningError,
    check_requirements,
    normalize_payload,
)
from .planner import fastest_order, naive_case_serial, plan_regression, replay_plan
from .simulator import execute_case, execute_sequence

__version__ = "1.0.0"

__all__ = [
    "MAX_CASES",
    "MAX_TRAJECTORY_STEPS",
    "InputValidationError",
    "OrchestratorError",
    "PlanningError",
    "check_requirements",
    "normalize_payload",
    "plan_regression",
    "replay_plan",
    "execute_sequence",
    "execute_case",
    "naive_case_serial",
    "fastest_order",
    "__version__",
]
