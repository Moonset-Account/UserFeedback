"""Sparse-factor elimination planner (see README for the public API)."""

from .core import (
    MAX_ELIMINABLE,
    Factor,
    FactorError,
    InfeasibleBudget,
    Plan,
    StepTrace,
    dense_factor,
    describe,
    execute,
    min_degree_order,
    min_fill_order,
    plan,
)

__all__ = [
    "MAX_ELIMINABLE",
    "Factor",
    "FactorError",
    "InfeasibleBudget",
    "Plan",
    "StepTrace",
    "dense_factor",
    "describe",
    "execute",
    "min_degree_order",
    "min_fill_order",
    "plan",
]
