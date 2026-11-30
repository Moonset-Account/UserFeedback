"""Shared builders for the progress-tracker tests.

The main scenario mirrors the review case in the task: a small operator graph
with one explicit feedback edge and two mutually incomparable lingering input
times that have not been processed yet.
"""

from __future__ import annotations

from progress_tracker import (
    Capability,
    Edge,
    Message,
    ProgressTracker,
    Time,
    TimeBounds,
)

# The finite two-dimensional upper bound used throughout the tests.
UPPER = Time(8, 8)


def empty_tracker(upper: Time = UPPER, max_states: int = 200_000) -> ProgressTracker:
    return ProgressTracker(TimeBounds(Time(0, 0), upper), max_states=max_states)


def build_feedback_tracker(upper: Time = UPPER) -> ProgressTracker:
    """A -> O (batch), O -> A (feedback batch), O is the output.

    Two input messages to ``O`` are left unprocessed at mutually incomparable
    times ``(0, 5)`` and ``(5, 0)``.  Both ``A`` and ``O`` hold a capability
    covering the whole bounded box, so every in-bound derivation is allowed.
    """
    tracker = empty_tracker(upper)
    tracker.add_operator("A")
    tracker.add_operator("O")
    tracker.declare_output("O")
    tracker.add_edge(Edge("A", "O", (1, 0)))
    tracker.add_edge(Edge("O", "A", (1, 0), feedback=True))
    box = TimeBounds(Time(0, 0), upper)
    tracker.add_capability("A-main", Capability("A", box.lower, box.upper))
    tracker.add_capability("O-main", Capability("O", box.lower, box.upper))
    return tracker


def add_lingering(tracker: ProgressTracker) -> tuple[int, int]:
    """Add the two incomparable unprocessed messages; return their ids."""
    first = tracker.add_message(Message("A", "O", Time(0, 5)))
    second = tracker.add_message(Message("A", "O", Time(5, 0)))
    assert first is not None and second is not None
    return first, second


def add_results(tracker: ProgressTracker) -> tuple[int, int]:
    """Process two results at incomparable times ``(2, 6)`` and ``(7, 1)``."""
    first = tracker.add_message(Message("A", "O", Time(2, 6)))
    second = tracker.add_message(Message("A", "O", Time(7, 1)))
    assert first is not None and second is not None
    tracker.settle(first)
    tracker.settle(second)
    return first, second
