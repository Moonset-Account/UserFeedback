"""Steady-state capacity estimation for a small multi-class gateway.

Public API:
    RequestClass, Capacity, Headroom, NORMAL, EMERGENCY
    reachable_states, admitted, resource_usage, transitions
    evaluate_capacity, Evaluation, StateWeight
    select_configuration, Selection, CandidateResult
"""

from .model import (
    EMERGENCY,
    NORMAL,
    Capacity,
    Headroom,
    RequestClass,
    as_fraction,
)
from .selection import CandidateResult, Selection, select_configuration
from .solver import (
    Evaluation,
    StateWeight,
    admitted,
    evaluate_capacity,
    reachable_states,
    resource_usage,
    stationary_weights,
    transitions,
)

__all__ = [
    "EMERGENCY",
    "NORMAL",
    "Capacity",
    "CandidateResult",
    "Evaluation",
    "Headroom",
    "RequestClass",
    "Selection",
    "StateWeight",
    "admitted",
    "as_fraction",
    "evaluate_capacity",
    "reachable_states",
    "resource_usage",
    "select_configuration",
    "stationary_weights",
    "transitions",
]
