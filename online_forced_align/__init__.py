"""Online forced alignment kernel for streaming transcription tokens.

Public API::

    from online_forced_align import (
        OnlineForcedAligner,
        align_full,
        Publication, FinalAlignment, ...
        build_states, enumerate_all_paths,
    )

See ``README.md`` and the docstrings in :mod:`online_forced_align.kernel`.
"""

from .kernel import (
    CHECKPOINT_FORMAT,
    CHECKPOINT_VERSION,
    CheckpointError,
    EnumeratedPath,
    FinalAlignment,
    FrameAssignment,
    IncompleteStreamError,
    OnlineAlignError,
    OnlineForcedAligner,
    Publication,
    PublishEvent,
    StateAlternative,
    StateRef,
    TiePoint,
    TokenLock,
    TokenSpan,
    align_full,
    build_states,
    compute_consensus,
    enumerate_all_paths,
    forward_dp,
    legal_predecessors,
    legal_successors,
    normalize_frame,
    shortest_distances,
    skip_legal,
    terminal_state_ids,
)

__version__ = "1.0.0"

__all__ = [
    "OnlineForcedAligner",
    "align_full",
    "Publication",
    "PublishEvent",
    "FrameAssignment",
    "TokenLock",
    "FinalAlignment",
    "TiePoint",
    "StateAlternative",
    "TokenSpan",
    "EnumeratedPath",
    "StateRef",
    "OnlineAlignError",
    "IncompleteStreamError",
    "CheckpointError",
    "CHECKPOINT_FORMAT",
    "CHECKPOINT_VERSION",
    "build_states",
    "compute_consensus",
    "enumerate_all_paths",
    "forward_dp",
    "legal_predecessors",
    "legal_successors",
    "normalize_frame",
    "shortest_distances",
    "skip_legal",
    "terminal_state_ids",
]
