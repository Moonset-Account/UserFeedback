"""Public API for :mod:`keepalive_merge`.

See :mod:`keepalive_merge.model` for the merge algorithm and the meaning of
every field; this package only re-exports the stable surface.
"""

from .model import (
    MODULUS,
    Copy,
    Generation,
    GroupMerge,
    GroupStats,
    LinkReport,
    MergeInputError,
    MergeResult,
    Packet,
    ProbeGroup,
    merge_probe_groups,
    resolve_period,
)

__all__ = [
    "MODULUS",
    "Copy",
    "Generation",
    "GroupMerge",
    "GroupStats",
    "LinkReport",
    "MergeInputError",
    "MergeResult",
    "Packet",
    "ProbeGroup",
    "merge_probe_groups",
    "resolve_period",
]

__version__ = "1.0.0"
