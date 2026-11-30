"""Mergeable fixed-point balance transformation engine.

Public API
----------
- :data:`INF`, :data:`NEG_INF`: integer-compatible infinity sentinels.
- :class:`IntegerInterval`: inclusive integer interval (possibly unbounded).
- :class:`Summary`: serialisable segment summary (a saturated affine map).
- :func:`leaf_summary`: build the summary of one record.
- :func:`concat`: merge two adjacent summaries.
- :func:`evaluate`: apply a summary to an integer start value.
- :func:`preimage`: reverse lookup of legal start values for an output range.
- :class:`PartitionTree`: segment tree over one partition.
- :class:`Engine`: collection of named partitions.
"""

from .infinity import INF, NEG_INF, Infinity
from .interval import IntegerInterval
from .operator import (
    Summary,
    concat,
    decode_summary,
    encode_summary,
    evaluate,
    identity,
    leaf_summary,
    preimage,
)
from .tree import PartitionTree
from .engine import Engine

__all__ = [
    "INF",
    "NEG_INF",
    "Infinity",
    "IntegerInterval",
    "Summary",
    "concat",
    "decode_summary",
    "encode_summary",
    "evaluate",
    "identity",
    "leaf_summary",
    "preimage",
    "PartitionTree",
    "Engine",
]
