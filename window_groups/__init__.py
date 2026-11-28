"""Batched, checkpointable GROUPS-frame window aggregation.

Public API::

    from window_groups import (
        GroupFrameSpec, GroupsWindowOperator, WindowOutput, WindowError,
        OrderedMultiset, iter_sorted_chunks, run_batches, run_with_checkpoint,
        reference_window, compare_outputs,
    )
"""

from .core import (
    AGGREGATE_NAMES,
    CHECKPOINT_VERSION,
    CURRENT_ROW,
    EXCLUSIONS,
    GROUP,
    NO_OTHERS,
    TIES,
    GroupFrameSpec,
    GroupsWindowOperator,
    OrderedMultiset,
    WindowError,
    WindowOutput,
    compare_outputs,
    digest_outputs,
    iter_sorted_chunks,
    reference_window,
    run_batches,
    run_with_checkpoint,
)

__all__ = [
    "AGGREGATE_NAMES",
    "CHECKPOINT_VERSION",
    "CURRENT_ROW",
    "EXCLUSIONS",
    "GROUP",
    "NO_OTHERS",
    "TIES",
    "GroupFrameSpec",
    "GroupsWindowOperator",
    "OrderedMultiset",
    "WindowError",
    "WindowOutput",
    "compare_outputs",
    "digest_outputs",
    "iter_sorted_chunks",
    "reference_window",
    "run_batches",
    "run_with_checkpoint",
]

__version__ = "1.0.0"
