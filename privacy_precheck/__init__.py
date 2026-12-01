"""privacy_precheck - arithmetic-graph precision prechecker.

Public API::

    from privacy_precheck import PrecheckRequest, precheck, validate_plan
    result = precheck(request_dict_or_request)
    print(result.summary())

The solver finds the minimum-transform-cost legal schedule for all designated
outputs of an arithmetic graph (<= 10 nodes) composed of ciphertext inputs,
binary additions and multiplications and shared subexpressions.  It reports
pointwise value/error bounds, the ordered transformation plan, transform
counts, and - when precision cannot be reached - the first exhausted constraint.
"""

from .model import (
    Bound,
    ConstraintCheck,
    CiphertextSpec,
    DownRule,
    FailureReport,
    GraphSpec,
    NodeSpec,
    Plan,
    PrecheckRequest,
    PrecheckResult,
    Ruleset,
    ScaleRule,
    Step,
)
from .planner import precheck, validate_plan, compute_reachable_states

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "precheck",
    "validate_plan",
    "compute_reachable_states",
    "PrecheckRequest",
    "PrecheckResult",
    "Plan",
    "Step",
    "Bound",
    "FailureReport",
    "ConstraintCheck",
    "GraphSpec",
    "NodeSpec",
    "CiphertextSpec",
    "Ruleset",
    "DownRule",
    "ScaleRule",
]
