"""Embedded-runtime small-object size-class selector and slab allocator.

The package implements a deterministic, exhaustive search over size tables
(sub-sets of at most four slot sizes) and over every legal placement of
segments and slots, minimising the worst-case peak of requested pages across
a fixed collection of allocation/free traces.

Public API
----------
- :class:`SizeClass`
- :class:`Allocation`, :class:`Free`, :func:`alloc`, :func:`free`
- :class:`Segment`, :class:`Schedule`
- :func:`simulate`        -- exhaustive planner for one trace and one table
- :class:`OptimizationResult`, :func:`optimize_size_table`
- :class:`FreeSpaceInventory`, :class:`InventorySnapshot`, :func:`inspect_free_space`
"""

from .model import SizeClass, Allocation, Free, Segment, Schedule, alloc, free
from .engine import (
    simulate,
    FreeSpaceInventory,
    InventorySnapshot,
    inspect_free_space,
    InfeasibleTrace,
)
from .optimizer import OptimizationResult, optimize_size_table

__all__ = [
    "SizeClass",
    "Allocation",
    "Free",
    "Segment",
    "Schedule",
    "alloc",
    "free",
    "simulate",
    "FreeSpaceInventory",
    "InventorySnapshot",
    "inspect_free_space",
    "InfeasibleTrace",
    "OptimizationResult",
    "optimize_size_table",
]
