"""Per-failure survival curve estimation from incomplete observation records."""

from .estimator import (
    FailureRecord,
    IntervalCensoredCase,
    RightCensoredCase,
    Step,
    SurvivalResult,
    build_survival_curve,
    fit,
    gaps_in,
    merge_spans,
    reconcile,
)
from .model import DataError, Failure, Observation

__all__ = [
    "DataError",
    "Failure",
    "FailureRecord",
    "IntervalCensoredCase",
    "Observation",
    "RightCensoredCase",
    "Step",
    "SurvivalResult",
    "build_survival_curve",
    "fit",
    "gaps_in",
    "merge_spans",
    "reconcile",
]

__version__ = "1.0.0"
