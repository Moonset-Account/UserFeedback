"""release_gate: pure in-memory pre-release visibility acceptance checks."""

from .compare import InconsistencyReport, compare_classifications
from .engine import ProgressRecord, StepView, internal_closure, simulate
from .errors import GateSimError, GateValidationError
from .state_machine import (
    HIDDEN,
    MAX_QUERIES,
    MAX_STATES,
    Classification,
    StateMachine,
)

__all__ = [
    "HIDDEN",
    "MAX_QUERIES",
    "MAX_STATES",
    "Classification",
    "GateSimError",
    "GateValidationError",
    "InconsistencyReport",
    "ProgressRecord",
    "StateMachine",
    "StepView",
    "compare_classifications",
    "internal_closure",
    "simulate",
]
