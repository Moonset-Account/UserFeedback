"""forensic_ts — timestamp reconciliation for electronic evidence handover.

A stdlib-only forensic library that tests whether a sparse set of file
timestamps spread across three media can be jointly explained by a single copy
session (one tool, one fixed pair of media clock offsets, manifest-ordered
completion).  See ``README.md`` for the full API and semantics.
"""

from .api import (
    BatchResult,
    FileCandidate,
    FileReport,
    check_file,
    diagnose,
    resolve_tool,
    solve_batch,
)
from .compile import Explanation, InfeasibleCandidate, Witness, evaluate_candidate, verify_explanation
from .core import ConflictFinding, ConflictReport
from .model import (
    BUILTIN_TOOLS,
    BUILTIN_TOOL_BY_ID,
    Anchor,
    Batch,
    CopyTool,
    DirectoryListing,
    Field,
    Interval,
    MediumProfile,
    Observation,
    ObservationRef,
    RuleKind,
)
from .rounding import RoundingMode, RoundingSpec
from .synthetic import (
    Scenario,
    build_consistent_three_media_scenario,
    build_interleaved_scenario,
    build_rounding_conflict_scenario,
    build_reversal_conflict_scenario,
)

__version__ = "1.0.0"

__all__ = [
    # rounding
    "RoundingMode",
    "RoundingSpec",
    # domain
    "Field",
    "RuleKind",
    "Anchor",
    "Interval",
    "MediumProfile",
    "Observation",
    "ObservationRef",
    "CopyTool",
    "DirectoryListing",
    "Batch",
    "BUILTIN_TOOLS",
    "BUILTIN_TOOL_BY_ID",
    # results / API
    "Witness",
    "Explanation",
    "InfeasibleCandidate",
    "ConflictFinding",
    "ConflictReport",
    "FileCandidate",
    "FileReport",
    "BatchResult",
    "solve_batch",
    "diagnose",
    "check_file",
    "evaluate_candidate",
    "verify_explanation",
    "resolve_tool",
    # synthetic validation scenarios
    "Scenario",
    "build_consistent_three_media_scenario",
    "build_reversal_conflict_scenario",
    "build_rounding_conflict_scenario",
    "build_interleaved_scenario",
    "__version__",
]
