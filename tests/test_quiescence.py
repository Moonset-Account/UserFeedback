"""Tests for the distributed quiescence detection module."""

import unittest

from quiescence import (
    Ack,
    Deliver,
    Idle,
    QuiescenceDetector,
    Send,
    TraceError,
    check_trace,
    enumerate_delivery_orders,
    first_quiescence_event,
    parent_dependencies,
)


class BasicQuiescenceTest(unittest.TestCase):
    def test_simple_round_reaches_quiescence(self):
        participants = {"A", "B"}
        events = [
            Send("m1", round=1, src="A", dst="B"),      # 0
            Deliver("m1", copy=0),                       # 1
            Ack("m1", copy=0),                           # 2
            Idle("B", round=1),                          # 3
            Idle("A", round=1),                          # 4
        ]
        result = first_quiescence_event(participants, "A", events, round=1)
        self.assertIsNotNone(result)
        index, event = result
        # A stays active until it reports idle; quiescence only after event 4.
        self.assertEqual(index, 4)
        self.assertEqual(event, Idle("A", round=1))

    def test_detector_requires_known_initiator(self):
        with self.assertRaises(ValueError):
            QuiescenceDetector({"A", "B"}, "Z")
        with self.assertRaises(ValueError):
            QuiescenceDetector(set(), "A")

    def test_never_quiescent_returns_none(self):
        participants = {"A", "B"}
        events = [
            Send("m1", round=1, src="A", dst="B"),
            Deliver("m1"),
            Idle("B", round=1),
            Idle("A", round=1),
            # ack for m1 never arrives
        ]
        self.assertIsNone(
            first_quiescence_event(participants, "A", events, round=1)
        )
        report = check_trace(participants, "A", events)
        self.assertTrue(report.ok)
        self.assertFalse(report.quiescent[1])
        self.assertEqual(report.first_quiescence[1], None)
        self.assertEqual(report.outstanding_chains[1], [("m1",)])


class DerivedWorkTest(unittest.TestCase):
    """All nodes idle while the causal chain still holds work -> must wait."""

    def setUp(self):
        self.participants = {"A", "B", "C"}
        self.events = [
            Send("m1", round=1, src="A", dst="B"),                    # 0
            Deliver("m1"),                                            # 1
            Send("m2", round=1, src="B", dst="C", parent="m1"),       # 2
            Ack("m1"),                                                # 3
            Idle("B", round=1),                                       # 4
            Idle("A", round=1),                                       # 5
            # <-- every node is idle here, but m2 is still unreturned
            Deliver("m2"),                                            # 6
            Ack("m2"),                                                # 7
            Idle("C", round=1),                                       # 8
        ]

    def test_idle_nodes_with_outstanding_work_are_not_quiescent(self):
        det = QuiescenceDetector(self.participants, "A")
        for event in self.events[:6]:
            det.apply(event)
        # All three participants are idle at this point...
        for node in self.participants:
            self.assertTrue(det.is_idle(node, round=1), node)
        self.assertEqual(det.active_nodes(round=1), frozenset())
        # ...yet the causal chain still holds unreturned work.
        self.assertFalse(det.is_quiescent(round=1))
        self.assertEqual(det.outstanding(round=1), ("m2",))
        self.assertEqual(det.outstanding_chains(round=1), [("m1", "m2")])

    def test_first_quiescence_waits_for_child_ack(self):
        result = first_quiescence_event(
            self.participants, "A", self.events, round=1
        )
        self.assertIsNotNone(result)
        index, event = result
        self.assertEqual(index, 8)
        self.assertEqual(event, Idle("C", round=1))

    def test_deeper_causal_chain_reported(self):
        det = QuiescenceDetector(self.participants, "A")
        det.apply(Send("m1", round=1, src="A", dst="B"))
        det.apply(Deliver("m1"))
        det.apply(Send("m2", round=1, src="B", dst="C", parent="m1"))
        det.apply(Deliver("m2"))
        det.apply(Send("m3", round=1, src="C", dst="A", parent="m2"))
        det.apply(Ack("m1"))
        det.apply(Ack("m2"))
        # Only m3 unreturned: chain runs from the root down to m3.
        self.assertEqual(det.outstanding_chains(round=1), [("m1", "m2", "m3")])


class RedeliveryAndReorderTest(unittest.TestCase):
    def test_ack_before_redelivered_copy_and_reawakening(self):
        participants = {"A", "B"}
        events = [
            Send("m1", round=1, src="A", dst="B", copy=0),   # 0
            Deliver("m1", copy=0),                            # 1
            Ack("m1", copy=0),                                # 2
            Idle("B", round=1),                               # 3
            Send("m1", round=1, src="A", dst="B", copy=1),   # 4 redelivery
            Ack("m1", copy=1),  # 5 ack observed BEFORE the copy arrives
            Idle("A", round=1),                               # 6
            Deliver("m1", copy=1),  # 7 late duplicate wakes B again
            Idle("B", round=1),                               # 8
        ]
        det = QuiescenceDetector(participants, "A")
        for event in events[:7]:
            det.apply(event)
        # The ack returned the work even though copy 1 is not yet observed.
        self.assertTrue(det.is_quiescent(round=1))

        result = first_quiescence_event(participants, "A", events, round=1)
        self.assertEqual(result[0], 6)

        # The late duplicate re-awakens B: quiescence is broken...
        det.apply(events[7])
        self.assertFalse(det.is_quiescent(round=1))
        self.assertEqual(det.active_nodes(round=1), frozenset({"B"}))
        # ...and holds again once B reports idle a second time.
        det.apply(events[8])
        self.assertTrue(det.is_quiescent(round=1))

    def test_duplicate_send_deliver_ack_are_deduplicated(self):
        participants = {"A", "B"}
        events = [
            Send("m1", round=1, src="A", dst="B"),
            Send("m1", round=1, src="A", dst="B"),   # duplicate send observed
            Deliver("m1"),
            Deliver("m1"),                            # duplicate delivery
            Ack("m1"),
            Ack("m1"),                                # duplicate ack
            Idle("B", round=1),
            Idle("A", round=1),
        ]
        det = QuiescenceDetector(participants, "A")
        for event in events:
            det.apply(event)
        self.assertTrue(det.is_quiescent(round=1))
        self.assertEqual(det.outstanding(round=1), ())

    def test_out_of_order_observation_of_distinct_copies(self):
        participants = {"A", "B"}
        events = [
            Send("m1", round=1, src="A", dst="B", copy=0),
            Send("m1", round=1, src="A", dst="B", copy=1),
            Ack("m1", copy=1),     # ack for copy 1 before its delivery
            Deliver("m1", copy=1),
            Deliver("m1", copy=0),
            Ack("m1", copy=0),
            Idle("B", round=1),
            Idle("A", round=1),
        ]
        det = QuiescenceDetector(participants, "A")
        for event in events:
            det.apply(event)
        self.assertTrue(det.is_quiescent(round=1))


class RoundIsolationTest(unittest.TestCase):
    def test_rounds_are_isolated(self):
        participants = {"A", "B"}
        events = [
            Send("m1", round=1, src="A", dst="B"),   # 0
            Deliver("m1"),                            # 1
            Ack("m1"),                                # 2
            Idle("B", round=1),                       # 3
            Idle("A", round=1),                       # 4 -> round 1 quiescent
            Send("m2", round=2, src="A", dst="B"),   # 5 new round
            Deliver("m2"),                            # 6
        ]
        det = QuiescenceDetector(participants, "A")
        for event in events:
            det.apply(event)
        self.assertTrue(det.is_quiescent(round=1))
        self.assertFalse(det.is_quiescent(round=2))
        self.assertEqual(det.outstanding(round=2), ("m2",))

        report = check_trace(participants, "A", events)
        self.assertTrue(report.ok)
        self.assertEqual(report.first_quiescence[1], (4, Idle("A", round=1)))
        self.assertIsNone(report.first_quiescence[2])

    def test_cross_round_parent_is_rejected(self):
        det = QuiescenceDetector({"A", "B"}, "A")
        det.apply(Send("m1", round=1, src="A", dst="B"))
        with self.assertRaises(TraceError):
            det.apply(Send("m2", round=2, src="B", dst="A", parent="m1"))


class TraceValidationTest(unittest.TestCase):
    def setUp(self):
        self.participants = {"A", "B"}

    def test_deliver_unknown_message(self):
        det = QuiescenceDetector(self.participants, "A")
        with self.assertRaises(TraceError):
            det.apply(Deliver("nope"))

    def test_ack_for_unsent_copy(self):
        det = QuiescenceDetector(self.participants, "A")
        det.apply(Send("m1", round=1, src="A", dst="B", copy=0))
        with self.assertRaises(TraceError):
            det.apply(Ack("m1", copy=1))

    def test_deliver_for_unsent_copy(self):
        det = QuiescenceDetector(self.participants, "A")
        det.apply(Send("m1", round=1, src="A", dst="B", copy=0))
        with self.assertRaises(TraceError):
            det.apply(Deliver("m1", copy=7))

    def test_conflicting_message_metadata(self):
        det = QuiescenceDetector(self.participants, "A")
        det.apply(Send("m1", round=1, src="A", dst="B"))
        with self.assertRaises(TraceError):
            det.apply(Send("m1", round=1, src="B", dst="A"))

    def test_unknown_participant(self):
        det = QuiescenceDetector(self.participants, "A")
        with self.assertRaises(TraceError):
            det.apply(Send("m1", round=1, src="A", dst="Z"))
        with self.assertRaises(TraceError):
            det.apply(Idle("Z", round=1))

    def test_unknown_parent(self):
        det = QuiescenceDetector(self.participants, "A")
        with self.assertRaises(TraceError):
            det.apply(Send("m2", round=1, src="A", dst="B", parent="m1"))

    def test_check_trace_collects_errors_and_continues(self):
        events = [
            Send("m1", round=1, src="A", dst="B"),
            Deliver("ghost"),          # illegal: unknown message
            Deliver("m1"),
            Ack("m1"),
            Idle("B", round=1),
            Idle("A", round=1),
        ]
        report = check_trace(self.participants, "A", events)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.errors), 1)
        self.assertIn("event 1", report.errors[0])
        # The scan continued past the bad event and found quiescence.
        self.assertEqual(report.first_quiescence[1], (5, Idle("A", round=1)))
        self.assertTrue(report.quiescent[1])


class NoLookaheadTest(unittest.TestCase):
    def test_decision_uses_only_observed_prefix(self):
        participants = {"A", "B"}
        prefix = [
            Send("m1", round=1, src="A", dst="B"),   # 0
            Deliver("m1"),                            # 1
            Ack("m1"),                                # 2
            Idle("B", round=1),                       # 3
            Idle("A", round=1),                       # 4 -> quiescent
        ]
        suffix = [
            Send("m2", round=1, src="A", dst="B"),   # 5 breaks quiescence
            Deliver("m2"),
        ]
        full = prefix + suffix
        # Quiescence is legitimately promised at index 4; later events may
        # break it again, but the first promise stands and does not depend
        # on anything after index 4.
        self.assertEqual(
            first_quiescence_event(participants, "A", prefix, round=1)[0], 4
        )
        self.assertEqual(
            first_quiescence_event(participants, "A", full, round=1)[0], 4
        )
        det = QuiescenceDetector(participants, "A")
        for event in full:
            det.apply(event)
        self.assertFalse(det.is_quiescent(round=1))


class EnumerationTest(unittest.TestCase):
    def test_single_constraint(self):
        orders = enumerate_delivery_orders(
            ["m1", "m2", "m3"], dependencies=[("m1", "m2")]
        )
        self.assertEqual(
            set(orders),
            {
                ("m1", "m2", "m3"),
                ("m1", "m3", "m2"),
                ("m3", "m1", "m2"),
            },
        )

    def test_chain_has_unique_order(self):
        orders = enumerate_delivery_orders(
            ["m1", "m2", "m3"],
            dependencies=[("m1", "m2"), ("m2", "m3")],
        )
        self.assertEqual(orders, [("m1", "m2", "m3")])

    def test_independent_messages_all_permutations(self):
        orders = enumerate_delivery_orders(["m1", "m2", "m3"])
        self.assertEqual(len(orders), 6)
        self.assertEqual(len(set(orders)), 6)

    def test_diamond(self):
        orders = enumerate_delivery_orders(
            ["m1", "m2", "m3", "m4"],
            dependencies=[
                ("m1", "m2"),
                ("m1", "m3"),
                ("m2", "m4"),
                ("m3", "m4"),
            ],
        )
        self.assertEqual(
            set(orders),
            {("m1", "m2", "m3", "m4"), ("m1", "m3", "m2", "m4")},
        )

    def test_parent_dependencies_helper(self):
        deps = parent_dependencies(
            [("m1", None), ("m2", "m1"), ("m3", "m2")]
        )
        self.assertEqual(deps, [("m1", "m2"), ("m2", "m3")])
        orders = enumerate_delivery_orders(["m1", "m2", "m3"], deps)
        self.assertEqual(orders, [("m1", "m2", "m3")])

    def test_cycle_is_rejected(self):
        with self.assertRaises(ValueError):
            enumerate_delivery_orders(
                ["m1", "m2"], dependencies=[("m1", "m2"), ("m2", "m1")]
            )

    def test_more_than_six_messages_rejected(self):
        with self.assertRaises(ValueError):
            enumerate_delivery_orders([f"m{i}" for i in range(7)])

    def test_six_messages_accepted(self):
        orders = enumerate_delivery_orders([f"m{i}" for i in range(6)])
        self.assertEqual(len(orders), 720)

    def test_unknown_message_in_dependency(self):
        with self.assertRaises(ValueError):
            enumerate_delivery_orders(["m1"], dependencies=[("m1", "m2")])

    def test_duplicate_message_ids_rejected(self):
        with self.assertRaises(ValueError):
            enumerate_delivery_orders(["m1", "m1"])

    def test_empty_input(self):
        self.assertEqual(enumerate_delivery_orders([]), [()])


if __name__ == "__main__":
    unittest.main()
