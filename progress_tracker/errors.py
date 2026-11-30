"""Exception hierarchy for the progress tracker."""

from __future__ import annotations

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
]


class ProgressTrackerError(Exception):
    """Base class for every error raised by this package."""


class GraphError(ProgressTrackerError):
    """The operator graph or the placement of a message is malformed."""


class UnknownOperator(GraphError):
    """A referenced operator is not part of the graph."""


class DuplicateEdge(GraphError):
    """An identical edge was added twice."""


class FeedbackError(GraphError):
    """A feedback edge does not close a cycle, or an unmarked cycle appeared."""


class OutOfBoundsError(ProgressTrackerError):
    """A time falls outside the finite two-dimensional bound."""


class TrackerStateError(ProgressTrackerError):
    """The tracker was asked about state it does not hold."""


class UnknownMessage(TrackerStateError):
    """No unprocessed message with the given identifier exists."""


class UnknownCapability(TrackerStateError):
    """No capability with the given identifier is held by the operator."""


class CapabilityViolation(ProgressTrackerError):
    """A capability was asked to generate a time it is not entitled to."""


class ProjectionLimitError(ProgressTrackerError):
    """The future projection exceeded its state budget."""
