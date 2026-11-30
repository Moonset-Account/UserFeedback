"""Edge cases: fan-out, multiple outputs, degenerate feedback, capability cuts."""

from __future__ import annotations

import unittest

from progress_tracker import (
    Capability,
    Edge,
    Message,
    ProgressTracker,
    Time,
)
from tests.support import UPPER, build_feedback_tracker, empty_tracker


class FanOutTests(unittest.TestCase):
    def test_one_settlement_derives_every_out_edge_of_the_target(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("S", "A", (0, 0)))
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("A", "C", (0, 1)))
        tracker.add_edge(Edge("A", "D", (0, 0)))
        tracker.declare_output("B")
        tracker.declare_output("C")
        tracker.declare_output("D")
        for op in ("S", "A", "B", "C", "D"):
            tracker.add_capability(op, Capability(op, Time(0, 0), UPPER))
        message_id = tracker.add_message(Message("S", "A", Time(2, 3)))
        settlement = tracker.settle(message_id)
        # A has three out-edges; each derives one follow-up message.
        derived = sorted(m.target for _, m in settlement.derived)
        self.assertEqual(derived, ["B", "C", "D"])
        self.assertEqual(tracker.pending("B").times, (Time(3, 3),))
        self.assertEqual(tracker.pending("C").times, (Time(2, 4),))
        self.assertEqual(tracker.pending("D").times, (Time(2, 3),))

    def test_two_messages_merge_into_antichain(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (0, 0)))
        tracker.add_edge(Edge("C", "B", (0, 0)))
        tracker.declare_output("B")
        for op in ("A", "B", "C"):
            tracker.add_capability(op, Capability(op, Time(0, 0), UPPER))
        tracker.add_message(Message("A", "B", Time(0, 2)))
        tracker.add_message(Message("C", "B", Time(2, 0)))
        self.assertEqual(tracker.pending("B").times, (Time(0, 2), Time(2, 0)))

    def test_multiple_terminals_are_independent(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("A", "C", (0, 1)))
        tracker.declare_output("B")
        tracker.declare_output("C")
        for op in ("A", "B", "C"):
            tracker.add_capability(op, Capability(op, Time(0, 0), UPPER))
        # A message already in flight to B is a future arrival at B but not C.
        tracker.add_message(Message("A", "B", Time(1, 1)))
        self.assertEqual(tracker.pending("B").times, (Time(1, 1),))
        self.assertEqual(tracker.pending("C").times, ())
        self.assertFalse(tracker.seal("B", UPPER).sealed)
        self.assertTrue(tracker.seal("C", UPPER).sealed)


class DegenerateFeedbackTests(unittest.TestCase):
    def test_zero_delta_feedback_terminates_by_visited_set(self) -> None:
        # A feedback edge that keeps time must not make the projection loop
        # forever: identical (operator, time) states are visited once.
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "O", (0, 0)))
        tracker.add_edge(Edge("O", "A", (0, 0), feedback=True))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), UPPER))
        tracker.add_capability("o", Capability("O", Time(0, 0), UPPER))
        tracker.add_message(Message("A", "O", Time(2, 2)))
        self.assertEqual(tracker.pending("O").times, (Time(2, 2),))

    def test_feedback_cycle_advancing_one_axis_is_finite(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "O", (0, 1)))
        tracker.add_edge(Edge("O", "A", (0, 1), feedback=True))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), UPPER))
        tracker.add_capability("o", Capability("O", Time(0, 0), UPPER))
        tracker.add_message(Message("A", "O", Time(3, 0)))
        # The message itself arrives at (3, 0); feedback arrivals (3, 1),
        # (3, 2), ... are all dominated by it.
        self.assertEqual(tracker.pending("O").times, (Time(3, 0),))

    def test_self_loop_feedback(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "A", (1, 0), feedback=True))
        tracker.declare_output("A")
        tracker.add_capability("a", Capability("A", Time(0, 0), UPPER))
        # A message to A needs an incoming edge other than the self-loop.
        tracker.add_operator("S")
        tracker.add_edge(Edge("S", "A", (0, 0)))
        tracker.add_capability("s", Capability("S", Time(0, 0), UPPER))
        tracker.add_message(Message("S", "A", Time(0, 0)))
        self.assertEqual(tracker.pending("A").times, (Time(0, 0),))


class CapabilityCutTests(unittest.TestCase):
    def _loop_tracker(self) -> ProgressTracker:
        """S -> A -> O -> A (feedback); the message waits at A."""
        tracker = empty_tracker()
        tracker.add_edge(Edge("S", "A", (0, 0)))
        tracker.add_edge(Edge("A", "O", (1, 0)))
        tracker.add_edge(Edge("O", "A", (1, 0), feedback=True))
        tracker.declare_output("O")
        for op in ("S", "A", "O"):
            tracker.add_capability(op, Capability(op, Time(0, 0), UPPER))
        tracker.add_message(Message("S", "A", Time(0, 0)))
        return tracker

    def test_degraded_capability_cuts_future_arrivals(self) -> None:
        tracker = self._loop_tracker()
        self.assertEqual(tracker.pending("O").times, (Time(1, 0),))
        # Degrading A to clamp (0, 0) forbids generating (1, 0).
        tracker.degrade_capability("A", "A", clamp=Time(0, 0))
        self.assertEqual(tracker.pending("O").times, ())

    def test_split_children_keep_rights(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "O", (0, 1)))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), UPPER))
        tracker.split_capability("a", "A", 2)
        # A message arrives at A from S; the split children keep the parent's
        # interval, so A may still generate the (1, 2) follow-up at O.
        tracker.add_edge(Edge("S", "A", (0, 0)))
        tracker.add_capability("s", Capability("S", Time(0, 0), UPPER))
        tracker.add_message(Message("S", "A", Time(1, 1)))
        self.assertEqual(tracker.pending("O").times, (Time(1, 2),))

    def test_releasing_all_tokens_empties_the_future(self) -> None:
        tracker = self._loop_tracker()
        self.assertNotEqual(tracker.pending("O").times, ())
        tracker.release_capability("S", "S")
        tracker.release_capability("A", "A")
        tracker.release_capability("O", "O")
        # A->O needs A; the feedback O->A needs O.  Both are released.
        self.assertEqual(tracker.pending("O").times, ())


class SettlementEdgeCaseTests(unittest.TestCase):
    def test_settling_at_the_upper_bound_drops_all_followups(self) -> None:
        tracker = empty_tracker(upper=Time(2, 2))
        tracker.add_edge(Edge("A", "O", (1, 0)))
        tracker.add_edge(Edge("O", "A", (1, 0), feedback=True))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), Time(2, 2)))
        tracker.add_capability("o", Capability("O", Time(0, 0), Time(2, 2)))
        message_id = tracker.add_message(Message("A", "O", Time(2, 2)))
        settlement = tracker.settle(message_id)
        # Every out-edge would land at (3, 2), outside the bound: all dropped.
        self.assertEqual(settlement.derived, ())
        self.assertEqual(len(settlement.dropped), 1)
        self.assertEqual(tracker.pending("O").times, ())

    def test_settlement_is_repeatable_for_distinct_messages(self) -> None:
        tracker = build_feedback_tracker()
        first = tracker.add_message(Message("A", "O", Time(0, 0)))
        second = tracker.add_message(Message("A", "O", Time(1, 1)))
        tracker.settle(first)
        with self.assertRaises(Exception):
            tracker.settle(first)  # already consumed
        receipt = tracker.settle(second)
        self.assertEqual(receipt.message_id, second)

    def test_derived_ids_are_unique_and_increasing(self) -> None:
        tracker = build_feedback_tracker()
        message_id = tracker.add_message(Message("A", "O", Time(0, 0)))
        settlement = tracker.settle(message_id)
        (derived_id, _) = settlement.derived[0]
        self.assertGreater(derived_id, message_id)
        self.assertIn(derived_id, [mid for mid, _ in tracker.unprocessed()])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
