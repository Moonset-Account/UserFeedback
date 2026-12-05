"""privacy_verify -- privacy verification for bounded integer biometric bins.

Public API overview
-------------------
Build a problem with :class:`TemplateProblem`, :class:`IntervalMarker` and
:class:`DistanceMarker`, or load a JSON spec with :func:`problem_from_dict` /
:func:`load_problem`, then call :func:`analyze`.

Example
-------
>>> from privacy_verify import analyze, IntervalMarker, TemplateProblem
>>> problem = TemplateProblem(
...     n=2,
...     bounds=((0, 9), (0, 9)),
...     markers=(
...         IntervalMarker((1, 1), 4, 6, label="sum-bin"),
...         IntervalMarker((1, -1), 1, 3, label="diff-bin"),
...     ),
...     sensitive=0,
... )
>>> report = analyze(problem)
>>> report.status
'unique'
>>> report.sensitive_value_unique
3
>>> report.minimum_exposing_subset.indices
(0, 1)
"""

from __future__ import annotations

__version__ = "1.0.0"

from .analysis import (
    ConflictReport,
    PrivacyReport,
    SensitiveValueReport,
    SubsetReport,
    analyze,
    evaluate_marker_subset,
    find_minimal_conflict,
    find_minimum_exposing_subsets,
    format_human_report,
)
from .constraints import LeRow
from .model import (
    AssignmentCheck,
    DistanceMarker,
    IntervalMarker,
    SpecError,
    TemplateProblem,
    check_assignment,
    load_problem,
    marker_holds,
    problem_from_dict,
)
from .solver import SolverNodeLimit, find_witness, is_feasible

__all__ = [
    "__version__",
    # model
    "TemplateProblem",
    "IntervalMarker",
    "DistanceMarker",
    "SpecError",
    "AssignmentCheck",
    "problem_from_dict",
    "load_problem",
    "marker_holds",
    "check_assignment",
    # constraints / solver
    "LeRow",
    "find_witness",
    "is_feasible",
    "SolverNodeLimit",
    # analysis
    "analyze",
    "PrivacyReport",
    "SensitiveValueReport",
    "SubsetReport",
    "ConflictReport",
    "evaluate_marker_subset",
    "find_minimum_exposing_subsets",
    "find_minimal_conflict",
    "format_human_report",
]
