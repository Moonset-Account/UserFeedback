"""Layered amount migration library (pure standard library).

Public API:

* :func:`migrate` -- migration entry point;
* :class:`DetailRow`, :class:`LevelConfig`, :class:`GroupTotal` -- inputs;
* :class:`MigrationResult`, :class:`DetailResult`, :class:`RecomputedTotal`,
  :class:`ConflictConstraint` -- outputs;
* :class:`MidpointRule` -- rounding rule enum;
* :func:`round_to_scale`, :func:`feasible_sum_bounds`,
  :func:`sum_is_consistent`, :func:`parse_decimal_amount` -- helpers.
"""

from .migration import (
    LEDGER_KEY,
    LEVELS,
    migrate,
)
from .model import (
    ConflictConstraint,
    DetailResult,
    DetailRow,
    GroupTotal,
    LevelConfig,
    MidpointRule,
    MigrationResult,
    RecomputedTotal,
    feasible_sum_bounds,
    parse_decimal_amount,
    round_to_scale,
    sum_is_consistent,
)
from .solver import BudgetExceeded

__all__ = [
    "migrate",
    "LEVELS",
    "LEDGER_KEY",
    "BudgetExceeded",
    "DetailRow",
    "LevelConfig",
    "GroupTotal",
    "MigrationResult",
    "DetailResult",
    "RecomputedTotal",
    "ConflictConstraint",
    "MidpointRule",
    "round_to_scale",
    "feasible_sum_bounds",
    "sum_is_consistent",
    "parse_decimal_amount",
]
