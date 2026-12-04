"""Exact whole-cent rounding operator for department x resource-pool cost
matrices with row/column total margins and locked cells."""

from .core import (
    ConflictItem,
    RoundingResult,
    round_cost_matrix,
    round_records,
    to_fraction,
)

__all__ = [
    "ConflictItem",
    "RoundingResult",
    "round_cost_matrix",
    "round_records",
    "to_fraction",
]
__version__ = "1.0.0"
