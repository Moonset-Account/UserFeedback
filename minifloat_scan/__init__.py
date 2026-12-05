"""Small custom floating-point prefix-scan (scan operator) toolkit.

Public API:
    MiniFloat, FloatValue, FINITE, INF, INVALID  -- format and values
    BlockSummary, ParallelScan, RowSource        -- scan / merge / replacement
"""
from .format import FINITE, INF, INVALID, FloatValue, MiniFloat
from .scan import BlockSummary, ParallelScan, RowSource

__all__ = [
    "MiniFloat",
    "FloatValue",
    "FINITE",
    "INF",
    "INVALID",
    "BlockSummary",
    "ParallelScan",
    "RowSource",
]
