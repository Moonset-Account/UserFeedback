"""Recovery read-planning module for an XOR-coded archive array.

Public API:

* :func:`plan_recovery` -- typed :class:`PlanRequest` in, :class:`PlanResult` out.
* :func:`plan_recovery_dict` -- plain JSON-style mapping in, dict out.
* :func:`request_from_dict` / :func:`parse_coefficient_mask` -- spec parsing.
* Data models: :class:`Block`, :class:`Target`, :class:`PlanRequest`,
  :class:`PlanResult`, :class:`RoundPlan`, :class:`Recombination`,
  :class:`AmbiguousOriginals`, :class:`ExcludedBlock`,
  :class:`PlanningInputError`.
* GF(2) helpers: :func:`combination_over_rows`, :func:`solve_gf2_system`,
  :func:`nullspace_witness`, :func:`dot`.

Run ``python -m recovery_planner spec.json`` for the command-line interface.
"""

from __future__ import annotations

from .gf2 import combination_over_rows, dot, nullspace_witness, solve_gf2_system
from .model import (
    AmbiguousOriginals,
    Block,
    ExcludedBlock,
    PlanRequest,
    PlanResult,
    PlanningInputError,
    Recombination,
    RoundPlan,
    Target,
)
from .planner import plan_recovery
from .spec_io import parse_coefficient_mask, plan_recovery_dict, request_from_dict

__all__ = [
    "AmbiguousOriginals",
    "Block",
    "ExcludedBlock",
    "PlanRequest",
    "PlanResult",
    "PlanningInputError",
    "Recombination",
    "RoundPlan",
    "Target",
    "combination_over_rows",
    "dot",
    "nullspace_witness",
    "parse_coefficient_mask",
    "plan_recovery",
    "plan_recovery_dict",
    "request_from_dict",
    "solve_gf2_system",
]

__version__ = "1.0.0"
