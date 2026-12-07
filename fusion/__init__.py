"""Model-output fusion over versioned classification trees.

Public API:

- :class:`ClassNode`, :class:`ClassTree` -- versioned classification tree.
- :class:`ModelSpec`, :class:`ModelObservation`, :class:`FusionRequest`,
  :class:`FusionResult`, :class:`LeafRange` -- engine data types.
- :class:`FusionEngine` -- registration and (batch) fusion.
- :mod:`fusion.solver` -- the underlying constrained least-squares solver.
"""
from .engine import (
    DuplicateRegistrationError,
    FusionEngine,
    FusionError,
    FusionRequest,
    FusionResult,
    LeafRange,
    ModelObservation,
    ModelSpec,
    UnknownModelError,
    UnknownOutputLabelError,
    UnknownVersionError,
)
from .tree import ClassNode, ClassTree

__all__ = [
    "ClassNode",
    "ClassTree",
    "DuplicateRegistrationError",
    "FusionEngine",
    "FusionError",
    "FusionRequest",
    "FusionResult",
    "LeafRange",
    "ModelObservation",
    "ModelSpec",
    "UnknownModelError",
    "UnknownOutputLabelError",
    "UnknownVersionError",
]
