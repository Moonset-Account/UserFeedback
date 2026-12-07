"""heap_planner: small-heap relocation planner for signed narrow references.

Public API:

Input model
    HeapSpec, BaseRegion, ObjectSpec, RefSpec, TrampolinePolicy

Planning
    plan_heap(spec, max_nodes=...)          -> Plan  (exact, optimal)
    plan_heap_greedy(spec)                  -> Plan  (fast heuristic baseline)

Byte rebuild / verification
    build_relocated_image(spec, plan)       -> bytearray
    verify_relocation(spec, plan, image=None)-> VerificationReport
    relocate_and_verify(spec, **kw)         -> RelocationResult
    check_plan(spec, plan)                  -> list[str] (empty == valid)
    assert_plan_valid(spec, plan)           -> raises PlanError

Synthetic data
    scenario(name)                          -> HeapSpec
    SCENARIO_NAMES                          -> tuple[str, ...]
    random_spec(rng, ...)                   -> HeapSpec

Errors
    HeapPlannerError, SpecError, EncodingError, PlanError,
    NoFeasibleLayout, SearchLimit
"""

from .model import (
    BaseRegion,
    EncodingError,
    HeapPlannerError,
    HeapSpec,
    NoFeasibleLayout,
    ObjectSpec,
    Plan,
    PlanError,
    RefRoute,
    RefSpec,
    SearchLimit,
    SpecError,
    TrampolinePlan,
    TrampolinePolicy,
    emitter_ids,
    validate_spec,
)
from .planner import plan_heap, plan_heap_greedy
from .verify import (
    RelocationResult,
    RefVerification,
    VerificationReport,
    assert_plan_valid,
    build_relocated_image,
    check_plan,
    relocate_and_verify,
    verify_relocation,
)
from .synthetic import SCENARIO_NAMES, random_spec, random_tight_spec, scenario

__all__ = [
    "BaseRegion",
    "EncodingError",
    "HeapPlannerError",
    "HeapSpec",
    "NoFeasibleLayout",
    "ObjectSpec",
    "Plan",
    "PlanError",
    "RefRoute",
    "RefSpec",
    "SearchLimit",
    "SpecError",
    "TrampolinePlan",
    "TrampolinePolicy",
    "validate_spec",
    "emitter_ids",
    "plan_heap",
    "plan_heap_greedy",
    "build_relocated_image",
    "verify_relocation",
    "relocate_and_verify",
    "check_plan",
    "assert_plan_valid",
    "RelocationResult",
    "RefVerification",
    "VerificationReport",
    "SCENARIO_NAMES",
    "random_spec",
    "random_tight_spec",
    "scenario",
]

__version__ = "1.0.0"
