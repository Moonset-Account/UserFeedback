"""plate_match: small-scale nameplate-to-tooling hole matching library.

Public API
----------
Data model:
    Interval, LabeledHole, ToolingBatch, RealHole, HolePairing,
    MatchSolution, BatchMatchResult, Exclusion, WearDirection

Orientation:
    Orientation, DEFAULT_ORIENTATIONS (0/90/180/270 degrees)

Matching:
    match_batch, match_batches, evaluate_pairing,
    check_wear_compatibility, wear_interval_for, wear_direction_for

Exclusion reason constants:
    REASON_NO_INJECTIVE_ASSIGNMENT, REASON_TRANSLATION_MISMATCH,
    REASON_OPPOSITE_WEAR_DIRECTION, REASON_EMPTY_WEAR_INTERSECTION
"""

from .model import (
    BatchMatchResult,
    Exclusion,
    HolePairing,
    Interval,
    LabeledHole,
    MatchSolution,
    RealHole,
    REASON_EMPTY_WEAR_INTERSECTION,
    REASON_NO_INJECTIVE_ASSIGNMENT,
    REASON_OPPOSITE_WEAR_DIRECTION,
    REASON_TRANSLATION_MISMATCH,
    ToolingBatch,
    WearDirection,
)
from .orientation import (
    DEFAULT_ORIENTATIONS,
    ORIENTATION_0,
    ORIENTATION_180,
    ORIENTATION_270,
    ORIENTATION_90,
    Orientation,
)
from .matcher import (
    check_wear_compatibility,
    evaluate_pairing,
    match_batch,
    match_batches,
    wear_direction_for,
    wear_interval_for,
)

__all__ = [
    "BatchMatchResult",
    "DEFAULT_ORIENTATIONS",
    "Exclusion",
    "HolePairing",
    "Interval",
    "LabeledHole",
    "MatchSolution",
    "ORIENTATION_0",
    "ORIENTATION_180",
    "ORIENTATION_270",
    "ORIENTATION_90",
    "Orientation",
    "REASON_EMPTY_WEAR_INTERSECTION",
    "REASON_NO_INJECTIVE_ASSIGNMENT",
    "REASON_OPPOSITE_WEAR_DIRECTION",
    "REASON_TRANSLATION_MISMATCH",
    "RealHole",
    "ToolingBatch",
    "WearDirection",
    "check_wear_compatibility",
    "evaluate_pairing",
    "match_batch",
    "match_batches",
    "wear_direction_for",
    "wear_interval_for",
]
