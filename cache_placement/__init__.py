"""Offline LLC slice/set-aware confidential-VM page placement.

Public API:
    SliceFormula, CacheTopology, Footprint
    Frame, PageRequest, ImagePolicy, PlannerConfig
    PlacementReport, RequestPlacement, GroupIntersection, WitnessPair,
    WitnessLine, ConflictCore
    solve
    PAGE_NORMAL, PAGE_HUGE
"""

from .cache import CacheTopology, Footprint, SliceFormula, WitnessLine
from .planner import (
    PAGE_HUGE,
    PAGE_NORMAL,
    ConflictCore,
    Frame,
    GroupIntersection,
    ImagePolicy,
    PageRequest,
    PlacementReport,
    PlannerConfig,
    RequestPlacement,
    WitnessPair,
    solve,
)

__all__ = [
    "CacheTopology",
    "Footprint",
    "SliceFormula",
    "Frame",
    "PageRequest",
    "ImagePolicy",
    "PlannerConfig",
    "PlacementReport",
    "RequestPlacement",
    "GroupIntersection",
    "WitnessPair",
    "WitnessLine",
    "ConflictCore",
    "solve",
    "PAGE_NORMAL",
    "PAGE_HUGE",
]
