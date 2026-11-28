"""Global gradient clipping over per-process gradient shards.

Public API
----------
``ParameterLayout(aliases, shard_of, shard_owners)``
    Logical-to-storage mapping, shard ownership and replica processes.
``GradientEntry(param, row, value)`` / ``GradientBlock(...)``
    A local sparse contribution and the upload unit that carries it.
``clip_step(layout, blocks, clip_norm, declared_blocks=...)``
    One stateless clipping step.
``GradientClipper(layout, clip_norm)``
    Incremental collector with ``declare``, ``submit`` and ``finalize``.
``StepResult``
    ``READY`` with the global norm, clipping coefficient and per-process
    updates, or ``PENDING`` while declared blocks are still missing.
"""

from .clipping import GradientClipper, clip_step
from .types import (
    ClipError,
    ConflictingBlockError,
    GradientBlock,
    GradientEntry,
    ParameterLayout,
    ShardRoutingError,
    StepResult,
    StepStatus,
    UnknownParameterError,
    UpdateEntry,
)

__all__ = [
    "ClipError",
    "ConflictingBlockError",
    "GradientBlock",
    "GradientClipper",
    "GradientEntry",
    "ParameterLayout",
    "ShardRoutingError",
    "StepResult",
    "StepStatus",
    "UnknownParameterError",
    "UpdateEntry",
    "clip_step",
]
