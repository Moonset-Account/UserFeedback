"""Sampling-slot placement and replay module.

Public API:
    Mapping, ScheduleSegment, TargetRegion, AccessSample, SlotConfig,
    Epoch, SampleAttribution, CorePlan, SolveResult, AccessKind,
    READ, WRITE,
    solve, build_epochs, resolve_samples,
    candidate_slots, evaluate_layout, enumerate_layouts,
    InfeasibleError.
"""

from .epochs import build_epochs, count_context_switches, resolve_samples
from .model import (
    WRITE,
    AccessKind,
    AccessSample,
    CorePlan,
    Epoch,
    Mapping,
    READ,
    SampleAttribution,
    ScheduleSegment,
    SlotConfig,
    SolveResult,
    TargetRegion,
)
from .slots import InfeasibleError, candidate_slots, enumerate_layouts, evaluate_layout
from .solver import solve

__all__ = [
    "AccessKind",
    "AccessSample",
    "CorePlan",
    "Epoch",
    "InfeasibleError",
    "Mapping",
    "READ",
    "SampleAttribution",
    "ScheduleSegment",
    "SlotConfig",
    "SolveResult",
    "TargetRegion",
    "WRITE",
    "build_epochs",
    "candidate_slots",
    "count_context_switches",
    "enumerate_layouts",
    "evaluate_layout",
    "resolve_samples",
    "solve",
]
