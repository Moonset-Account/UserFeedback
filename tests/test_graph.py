"""Tests for the operator graph and for reading in messages and capabilities."""

from __future__ import annotations

import unittest

from progress_tracker import (
    Capability,
    DuplicateEdge,
    Edge,
    FeedbackError,
    GraphError,
    Message,
    OutOfBoundsError,
    ProgressTracker,
    Time,
    TimeBounds,
    UnknownMessage,
    UnknownOperator,
)
from tests.support import UPPER, build_feedback_tracker, empty_tracker


class GraphTests(unittest.TestCase):
    def test_operators_are_tracked(self) -> None:
        tracker = empty_tracker()
        tracker.add_operator("A")
        tracker.add_edge(Edge("B", "C", (1, 0)))
        self.assertEqual(tracker.operators, ("A", "B", "C"))

    def test_edge_transforms_kept_per_edge(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("B", "C", (0, 1)))
        tracker.add_edge(Edge("C", "D", (0, 0)))
        deltas = {e.endpoint: e.delta for e in tracker.edges}
        self.assertEqual(deltas[("A", "B")], (1, 0))
        self.assertEqual(deltas[("B", "C")], (0, 1))
        self.assertEqual(deltas[("C", "D")], (0, 0))

    def test_duplicate_edge_rejected(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        with self.assertRaises(DuplicateEdge):
            tracker.add_edge(Edge("A", "B", (1, 0)))

    def test_unmarked_cycle_rejected(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("B", "C", (1, 0)))
        with self.assertRaises(FeedbackError):
            tracker.add_edge(Edge("C", "A", (1, 0)))

    def test_feedback_edge_must_close_cycle(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_operator("C")
        tracker.add_operator("D")
        with self.assertRaises(FeedbackError):
            tracker.add_edge(Edge("C", "D", (1, 0), feedback=True))

    def test_feedback_edge_accepted(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("B", "A", (1, 0), feedback=True))
        self.assertEqual(len(tracker.edges), 2)

    def test_declare_output_requires_operator(self) -> None:
        tracker = empty_tracker()
        with self.assertRaises(UnknownOperator):
            tracker.declare_output("ghost")

    def test_out_edges(self) -> None:
        tracker = build_feedback_tracker()
        self.assertEqual(len(tracker.out_edges("A")), 1)
        self.assertTrue(tracker.out_edges("O")[0].feedback)


class MessageInputTests(unittest.TestCase):
    def test_message_ids_are_stable_and_ordered(self) -> None:
        tracker = build_feedback_tracker()
        first = tracker.add_message(Message("A", "O", Time(0, 5)))
        second = tracker.add_message(Message("A", "O", Time(5, 0)))
        self.assertEqual((first, second), (1, 2))
        self.assertEqual(tracker.message(first), Message("A", "O", Time(0, 5)))

    def test_out_of_bounds_message_discarded(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        message = Message("A", "B", Time(9, 0))
        self.assertIsNone(tracker.add_message(message))
        self.assertEqual(tracker.unprocessed(), ())
        self.assertEqual(len(tracker.dropped), 1)
        self.assertIn("exceeds upper bound", tracker.dropped[0][1])

    def test_out_of_bounds_message_can_raise(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        with self.assertRaises(OutOfBoundsError):
            tracker.add_message(Message("A", "B", Time(0, 9)), out_of_bounds="raise")

    def test_message_requires_matching_edge(self) -> None:
        tracker = empty_tracker()
        tracker.add_operator("A")
        tracker.add_operator("B")
        with self.assertRaises(GraphError):
            tracker.add_message(Message("A", "B", Time(0, 0)))

    def test_message_requires_known_operators(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        with self.assertRaises(UnknownOperator):
            tracker.add_message(Message("A", "ghost", Time(0, 0)))

    def test_unknown_message_id(self) -> None:
        tracker = empty_tracker()
        with self.assertRaises(UnknownMessage):
            tracker.message(99)

    def test_remove_message_deletes_it_from_the_future(self) -> None:
        tracker = build_feedback_tracker()
        message_id = tracker.add_message(Message("A", "O", Time(0, 5)))
        removed = tracker.remove_message(message_id)
        self.assertEqual(removed.time, Time(0, 5))
        self.assertEqual(tracker.unprocessed(), ())
        self.assertEqual(tracker.pending("O").times, ())


class CapabilityInputTests(unittest.TestCase):
    def test_capability_must_match_operator(self) -> None:
        tracker = empty_tracker()
        with self.assertRaises(UnknownOperator):
            tracker.add_capability("cap", Capability("ghost", Time(0, 0), UPPER))

    def test_duplicate_capability_id_rejected(self) -> None:
        tracker = build_feedback_tracker()
        with self.assertRaises(Exception):
            tracker.add_capability(
                "A-main", Capability("A", Time(0, 0), UPPER)
            )

    def test_capability_beyond_bound_still_legal_value(self) -> None:
        # A capability object is pure data; the tracker's bound only gates
        # message generation, which is checked during settlement/projection.
        cap = Capability("A", Time(0, 0), Time(50, 50))
        self.assertTrue(cap.permits(Time(9, 9)))

    def test_bounds_types(self) -> None:
        tracker = ProgressTracker(Time(5, 5))
        self.assertEqual(tracker.bounds, TimeBounds(Time(0, 0), Time(5, 5)))
        self.assertEqual(tracker.upper, Time(5, 5))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
