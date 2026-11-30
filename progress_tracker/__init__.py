"""Progress tracking over a two-dimensional product-order clock.

Public API
==========

Model value objects (``progress_tracker.model``):

* :class:`Time` - a ``(batch, iteration)`` pair; ``a <= b`` iff both
  coordinates of ``a`` are ``<=`` those of ``b``.
* :class:`TimeBounds` - the finite inclusive box ``lower <= t <= upper``.
* :class:`Antichain` - an immutable *minimal* antichain of times that may still
  arrive, with :meth:`Antichain.drop` to withdraw one frontier point.
* :class:`Edge` - an operator-graph edge with a per-edge time transform
  (``(1, 0)``, ``(0, 1)`` or ``(0, 0)``) and a ``feedback`` flag.
* :class:`Message` - an unprocessed in-flight message at a time.
* :class:`Capability` - a sending capability valid on ``[time, clamp]`` that can
  be degraded, split or released, and only ever narrowed.

Engine (``progress_tracker.tracker``):

* :class:`ProgressTracker` - ``add_operator`` / ``add_edge`` / ``declare_output``
  / ``add_message`` / ``add_capability`` / ``settle`` / ``pending`` / ``seal``.
* :class:`Result`, :class:`Settlement`, :class:`SealReport` - the returned
  frozen snapshots.
"""

from .errors import (
    CapabilityViolation,
    DuplicateEdge,
    FeedbackError,
    GraphError,
    OutOfBoundsError,
    ProgressTrackerError,
    ProjectionLimitError,
    TrackerStateError,
    UnknownCapability,
    UnknownMessage,
    UnknownOperator,
)
from .model import (
    EDGE_DELTAS,
    FUTURE,
    Antichain,
    Capability,
    CapabilityStatus,
    Edge,
    Message,
    ProductOrder,
    Time,
    TimeBounds,
)
from .tracker import ProgressTracker, Result, SealReport, Settlement

__all__ = [
    "ProgressTrackerError",
    "GraphError",
    "UnknownOperator",
    "DuplicateEdge",
    "FeedbackError",
    "OutOfBoundsError",
    "TrackerStateError",
    "UnknownMessage",
    "UnknownCapability",
    "CapabilityViolation",
    "ProjectionLimitError",
    "EDGE_DELTAS",
    "FUTURE",
    "Time",
    "TimeBounds",
    "Antichain",
    "Edge",
    "Message",
    "Capability",
    "CapabilityStatus",
    "ProductOrder",
    "ProgressTracker",
    "Result",
    "Settlement",
    "SealReport",
]

__version__ = "1.0.0"
