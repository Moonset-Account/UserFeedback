"""Handwriting pen-order (笔迹先后) reconciliation.

Public API
----------
Model
    :class:`Stroke`      one pen-down..pen-up interval owned by one writer
    :class:`Crossing`    a crossing point, its observed upper ink layer and
                         the defer cost of that observation
    :class:`EventOrder`  a known pen-up/pen-down precedence
    :class:`Mark`        a temporally observable mark (down / up / pass)
    :class:`Problem`     the whole instance

Solving
    :func:`analyze`             cheapest deferred-observation set plus a
                                total timeline that can be re-checked crossing
                                by crossing
    :func:`optimal_precedence`  relative order of two marks across *all*
                                cheapest explanations

Results
    :class:`Solution`, :class:`CrossingVerdict`, :class:`PrecedenceResult`

Errors
    :class:`SolutionError`, :class:`InfeasibleProblem`,
    :class:`SearchLimitExceeded`
"""

from .model import Crossing, EventOrder, Mark, Problem, Stroke
from .solver import (
    CrossingVerdict,
    DEFAULT_SEARCH_LIMIT,
    InfeasibleProblem,
    PrecedenceResult,
    SearchLimitExceeded,
    Solution,
    SolutionError,
    analyze,
    optimal_precedence,
)

__all__ = [
    "Stroke",
    "Crossing",
    "EventOrder",
    "Mark",
    "Problem",
    "analyze",
    "optimal_precedence",
    "Solution",
    "CrossingVerdict",
    "PrecedenceResult",
    "SolutionError",
    "InfeasibleProblem",
    "SearchLimitExceeded",
    "DEFAULT_SEARCH_LIMIT",
]
