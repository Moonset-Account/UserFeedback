"""Tests for future projection, atomic settlement and result sealing."""

from __future__ import annotations

import unittest

from progress_tracker import (
    Capability,
    CapabilityViolation,
    Edge,
    Message,
    ProgressTracker,
    Time,
    TimeBounds,
)
from tests.support import (
    UPPER,
    add_lingering,
    add_results,
    build_feedback_tracker,
    empty_tracker,
)


class PendingProjectionTests(unittest.TestCase):
    def test_no_messages_means_empty_future(self) -> None:
        tracker = build_feedback_tracker()
        self.assertEqual(tracker.pending("O").times, ())

    def test_direct_arrival(self) -> None:
        tracker = build_feedback_tracker()
        tracker.add_message(Message("A", "O", Time(2, 3)))
        self.assertEqual(tracker.pending("O").times, (Time(2, 3),))

    def test_edge_transform_is_applied(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("B", "O", (0, 1)))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), UPPER))
        tracker.add_capability("b", Capability("B", Time(0, 0), UPPER))
        # The message is already in flight to B at (2, 2); only B -> O applies.
        tracker.add_message(Message("A", "B", Time(2, 2)))
        self.assertEqual(tracker.pending("O").times, (Time(2, 3),))

    def test_keep_time_edge_fans_out(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "B", (0, 0)))
        tracker.add_edge(Edge("B", "O", (1, 0)))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), UPPER))
        tracker.add_capability("b", Capability("B", Time(0, 0), UPPER))
        tracker.add_message(Message("A", "B", Time(1, 1)))
        self.assertEqual(tracker.pending("O").times, (Time(2, 1),))

    def test_feedback_edge_produces_minimal_frontier(self) -> None:
        tracker = build_feedback_tracker()
        add_lingering(tracker)
        self.assertEqual(
            tracker.pending("O").times, (Time(0, 5), Time(5, 0))
        )

    def test_feedback_edge_iterations_are_bounded(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("S", "A", (0, 0)))
        tracker.add_edge(Edge("A", "O", (1, 0)))
        tracker.add_edge(Edge("O", "A", (1, 0), feedback=True))
        tracker.declare_output("O")
        for op in ("S", "A", "O"):
            tracker.add_capability(op, Capability(op, Time(0, 0), UPPER))
        tracker.add_message(Message("S", "A", Time(0, 0)))
        # The feedback loop only advances the batch, so the earliest arrival at
        # O is (1, 0); every later batch step is dominated by it.
        frontier = tracker.pending("O")
        self.assertEqual(frontier.times, (Time(1, 0),))
        self.assertTrue(frontier.covers(Time(8, 0)))
        self.assertFalse(frontier.covers(Time(0, 1)))

    def test_out_of_bound_times_discarded(self) -> None:
        tracker = empty_tracker(upper=Time(2, 2))
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("B", "O", (1, 0)))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), Time(2, 2)))
        tracker.add_capability("b", Capability("B", Time(0, 0), Time(2, 2)))
        tracker.add_message(Message("A", "B", Time(2, 2)))
        # B -> O would land at (3, 2), which is out of bounds and dropped, so
        # nothing can still arrive at O.
        self.assertEqual(tracker.pending("O").times, ())

    def test_capability_entitlement_limits_projection(self) -> None:
        tracker = build_feedback_tracker()
        tracker.add_edge(Edge("S", "A", (0, 0)))
        tracker.add_capability("S-main", Capability("S", Time(0, 0), UPPER))
        tracker.release_capability("A-main", "A")
        tracker.add_message(Message("S", "A", Time(1, 1)))
        # A's capability is released, so A cannot generate the A->O arrival.
        self.assertEqual(tracker.pending("O").times, ())

    def test_in_flight_arrival_needs_no_capability(self) -> None:
        # A capability gates *generation*, not delivery: a message already
        # travelling to the output will arrive even with every token released.
        tracker = build_feedback_tracker()
        tracker.release_capability("A-main", "A")
        tracker.release_capability("O-main", "O")
        tracker.add_message(Message("A", "O", Time(3, 3)))
        self.assertEqual(tracker.pending("O").times, (Time(3, 3),))

    def test_projection_state_budget(self) -> None:
        from progress_tracker import ProjectionLimitError

        tracker = ProgressTracker(
            TimeBounds(Time(0, 0), Time(40, 40)), max_states=5
        )
        tracker.add_edge(Edge("A", "O", (1, 0)))
        tracker.add_edge(Edge("O", "A", (1, 0), feedback=True))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), Time(40, 40)))
        tracker.add_capability("o", Capability("O", Time(0, 0), Time(40, 40)))
        tracker.add_message(Message("A", "O", Time(0, 0)))
        with self.assertRaises(ProjectionLimitError):
            tracker.pending("O")


class SettlementTests(unittest.TestCase):
    def test_settle_derives_followups(self) -> None:
        tracker = build_feedback_tracker()
        message_id = tracker.add_message(Message("A", "O", Time(2, 6)))
        settlement = tracker.settle(message_id)
        self.assertEqual(settlement.message_id, message_id)
        self.assertEqual(settlement.delivered.time, Time(2, 6))
        # O -> A advances the batch: (3, 6)
        self.assertEqual(len(settlement.derived), 1)
        _, derived = settlement.derived[0]
        self.assertEqual((derived.source, derived.target), ("O", "A"))
        self.assertEqual(derived.time, Time(3, 6))
        # The settled message is gone; the derived one is unprocessed.
        remaining = [m for _, m in tracker.unprocessed()]
        self.assertEqual(remaining, [derived])
        # A delivered message to an output becomes a result atomically.
        self.assertEqual(len(settlement.results), 1)
        self.assertEqual(settlement.results[0].time, Time(2, 6))
        self.assertEqual(tracker.results("O"), settlement.results)

    def test_result_and_derived_are_committed_together(self) -> None:
        tracker = build_feedback_tracker()
        message_id = tracker.add_message(Message("A", "O", Time(1, 1)))
        settlement = tracker.settle(message_id)
        self.assertEqual(len(settlement.results), 1)
        self.assertEqual(len(settlement.derived), 1)
        self.assertEqual(tracker.results("O"), settlement.results)
        self.assertEqual(len(tracker.unprocessed()), 1)

    def test_failed_settlement_changes_nothing(self) -> None:
        tracker = build_feedback_tracker()
        tracker.release_capability("O-main", "O")
        message_id = tracker.add_message(Message("A", "O", Time(1, 1)))
        before = tracker.unprocessed()
        with self.assertRaises(CapabilityViolation):
            tracker.settle(message_id)
        self.assertEqual(tracker.unprocessed(), before)
        self.assertEqual(tracker.results("O"), ())
        self.assertEqual(tracker.capability("O-main", "O").status, "released")

    def test_out_of_bound_followup_dropped(self) -> None:
        tracker = empty_tracker(upper=Time(3, 3))
        tracker.add_edge(Edge("A", "B", (1, 0)))
        tracker.add_edge(Edge("B", "C", (1, 0)))
        tracker.add_capability("a", Capability("A", Time(0, 0), Time(3, 3)))
        message_id = tracker.add_message(Message("A", "B", Time(3, 0)))
        settlement = tracker.settle(message_id)
        # B -> C would land at (4, 0), outside the bound, so it never exists.
        self.assertEqual(settlement.derived, ())
        self.assertEqual(len(settlement.dropped), 1)
        edge, time = settlement.dropped[0]
        self.assertEqual((edge.endpoint, time), (("B", "C"), Time(4, 0)))
        self.assertEqual(tracker.unprocessed(), ())

    def test_settle_rejects_already_out_of_bound_message(self) -> None:
        tracker = build_feedback_tracker(upper=Time(2, 2))
        # Messages beyond the bound never enter, so ids are never issued.
        self.assertIsNone(tracker.add_message(Message("A", "O", Time(3, 3))))
        with self.assertRaises(Exception):
            tracker.settle(1)

    def test_unknown_message(self) -> None:
        tracker = build_feedback_tracker()
        with self.assertRaises(Exception):
            tracker.settle(12345)


class SealingTests(unittest.TestCase):
    def test_empty_output_seals_immediately(self) -> None:
        tracker = build_feedback_tracker()
        report = tracker.seal("O", UPPER)
        self.assertTrue(report.sealed)
        self.assertFalse(report.partial)
        self.assertEqual(report.released, ())
        self.assertEqual(report.withheld, ())

    def test_results_complete_when_no_future_remains(self) -> None:
        tracker = build_feedback_tracker()
        add_results(tracker)
        # All input messages are settled, but the feedback edge still carries
        # derived work, so the future is not empty yet.
        self.assertFalse(tracker.can_seal("O", UPPER))

    def test_result_covered_by_earlier_pending_arrival_is_withheld(self) -> None:
        tracker = build_feedback_tracker()
        add_lingering(tracker)
        add_results(tracker)
        report = tracker.seal("O", UPPER)
        self.assertFalse(report.sealed)
        self.assertEqual(report.released, ())
        self.assertEqual(len(report.withheld), 2)
        self.assertFalse(report.partial)

    def test_result_beyond_bound_withheld(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "O", (1, 0)))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), Time(8, 8)))
        message_id = tracker.add_message(Message("A", "O", Time(5, 5)))
        tracker.settle(message_id)
        report = tracker.seal("O", Time(4, 4))
        self.assertFalse(report.sealed)
        self.assertEqual(report.withheld_times, (Time(5, 5),))
        self.assertIn("exceeds bound", report.reason_for(report.withheld[0]))

    def test_release_requires_absent_future_and_bound(self) -> None:
        tracker = build_feedback_tracker()
        message_id = tracker.add_message(Message("A", "O", Time(1, 1)))
        tracker.settle(message_id)
        # Derived work on O->A is at (2, 1); O can still see it via A->O later.
        pending = tracker.pending("O")
        self.assertFalse(pending.covers(Time(1, 1)))
        reduced = pending
        for t in pending.times:
            reduced = reduced.drop(t)
        report = tracker.seal("O", UPPER, pending=reduced)
        self.assertTrue(report.sealed)
        self.assertEqual(report.released_times, (Time(1, 1),))

    def test_resolved_future_seals(self) -> None:
        tracker = empty_tracker()
        tracker.add_edge(Edge("A", "O", (1, 0)))
        tracker.declare_output("O")
        tracker.add_capability("a", Capability("A", Time(0, 0), Time(8, 8)))
        message_id = tracker.add_message(Message("A", "O", Time(2, 2)))
        tracker.settle(message_id)
        # O is a sink: settle leaves nothing pending at O.
        self.assertEqual(tracker.pending("O").times, ())
        report = tracker.seal("O", UPPER)
        self.assertTrue(report.sealed)
        self.assertEqual(report.released_times, (Time(2, 2),))


class CheckpointScenarioTests(unittest.TestCase):
    """The review case: one feedback edge plus two incomparable lingering times.

    Deleting one lingering point must release only *part* of the results.
    """

    def setUp(self) -> None:
        self.tracker = build_feedback_tracker()
        self.lingering = add_lingering(self.tracker)
        add_results(self.tracker)
        self.pending = self.tracker.pending("O")

    def test_pending_is_two_incomparable_points(self) -> None:
        self.assertEqual(
            self.pending.times, (Time(0, 5), Time(5, 0))
        )
        self.assertTrue(Time(0, 5).inconsistent(Time(5, 0)))

    def test_full_future_blocks_everything(self) -> None:
        report = self.tracker.seal("O", UPPER)
        self.assertFalse(report.sealed)
        self.assertEqual(report.released, ())
        self.assertEqual(len(report.withheld), 2)

    def test_dropping_one_point_releases_only_part(self) -> None:
        reduced = self.pending.drop(Time(0, 5))
        report = self.tracker.seal("O", UPPER, pending=reduced)
        self.assertFalse(report.sealed)
        self.assertTrue(report.partial)
        # (2, 6) is no longer covered by (0, 5); (7, 1) is still covered by (5, 0).
        self.assertEqual(report.released_times, (Time(2, 6),))
        self.assertEqual(report.withheld_times, (Time(7, 1),))

    def test_dropping_the_other_point_releases_the_other_part(self) -> None:
        reduced = self.pending.drop(Time(5, 0))
        report = self.tracker.seal("O", UPPER, pending=reduced)
        self.assertFalse(report.sealed)
        self.assertTrue(report.partial)
        self.assertEqual(report.released_times, (Time(7, 1),))
        self.assertEqual(report.withheld_times, (Time(2, 6),))

    def test_dropping_both_points_seals_all(self) -> None:
        reduced = self.pending.drop(Time(0, 5)).drop(Time(5, 0))
        report = self.tracker.seal("O", UPPER, pending=reduced)
        self.assertTrue(report.sealed)
        self.assertFalse(report.partial)
        self.assertEqual(report.released_times, (Time(2, 6), Time(7, 1)))

    def test_partial_release_never_includes_blocked_result(self) -> None:
        for dropped in (Time(0, 5), Time(5, 0)):
            report = self.tracker.seal("O", UPPER, pending=self.pending.drop(dropped))
            remaining = [t for t in self.pending.times if t != dropped]
            for result in report.withheld:
                self.assertTrue(
                    any(p.leq(result.time) for p in remaining),
                    f"withheld {result} should be blocked by a remaining point",
                )

    def test_seal_of_restricted_result_subset(self) -> None:
        released, withheld = self.tracker.results("O")
        reduced = self.pending.drop(Time(0, 5))
        report = self.tracker.seal(
            "O", UPPER, pending=reduced, results=[released]
        )
        self.assertEqual(report.released, (released,))
        self.assertEqual(report.withheld, ())

    def test_removing_the_actual_lingering_message_releases_part(self) -> None:
        # Physically cancelling the (0, 5) input also removes the work it would
        # have fed back through A, so that exact point disappears.  Derived
        # work from the already-settled result at (2, 6) still reaches O at
        # (4, 6); that is genuine future work, not a resurrected point.
        self.tracker.remove_message(self.lingering[0])
        pending = self.tracker.pending("O")
        self.assertNotIn(Time(0, 5), pending.times)
        self.assertEqual(pending.times, (Time(4, 6), Time(5, 0)))
        report = self.tracker.seal("O", UPPER)
        self.assertTrue(report.partial)
        self.assertEqual(report.released_times, (Time(2, 6),))
        self.assertEqual(report.withheld_times, (Time(7, 1),))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
