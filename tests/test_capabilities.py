"""Unit tests for capabilities: degradation, split, release and entitlement."""

from __future__ import annotations

import unittest

from progress_tracker import (
    Capability,
    CapabilityStatus,
    CapabilityViolation,
    Edge,
    Message,
    ProgressTracker,
    Time,
    TimeBounds,
)


class CapabilityValueTests(unittest.TestCase):
    def test_permits_inside_interval_only(self) -> None:
        cap = Capability("A", Time(1, 1), Time(3, 3))
        self.assertTrue(cap.permits(Time(1, 1)))
        self.assertTrue(cap.permits(Time(3, 3)))
        self.assertTrue(cap.permits(Time(2, 3)))
        self.assertFalse(cap.permits(Time(0, 0)))
        self.assertFalse(cap.permits(Time(4, 2)))

    def test_degrade_only_narrows(self) -> None:
        cap = Capability("A", Time(1, 1), Time(5, 5))
        narrowed = cap.degrade(clamp=Time(3, 3))
        self.assertEqual(narrowed.status, CapabilityStatus.DEGRADED)
        self.assertFalse(narrowed.permits(Time(4, 4)))
        self.assertTrue(narrowed.permits(Time(3, 3)))

    def test_degrade_can_raise_lower_bound(self) -> None:
        cap = Capability("A", Time(1, 1), Time(5, 5))
        narrowed = cap.degrade(time=Time(2, 2))
        self.assertFalse(narrowed.permits(Time(1, 1)))
        self.assertTrue(narrowed.permits(Time(2, 2)))

    def test_degrade_cannot_widen_or_reverse(self) -> None:
        cap = Capability("A", Time(2, 2), Time(5, 5))
        with self.assertRaises(ValueError):
            cap.degrade(clamp=Time(6, 6))
        with self.assertRaises(ValueError):
            cap.degrade(time=Time(1, 1))
        with self.assertRaises(ValueError):
            cap.degrade(time=Time(4, 4), clamp=Time(3, 3))

    def test_derived_cannot_widen_parent(self) -> None:
        parent = Capability("A", Time(1, 1), Time(3, 3))
        with self.assertRaises(ValueError):
            Capability("A", Time(1, 1), Time(4, 4), parent=parent)
        with self.assertRaises(ValueError):
            Capability("A", Time(0, 0), Time(3, 3), parent=parent)

    def test_split_never_widens(self) -> None:
        parent = Capability("A", Time(1, 1), Time(3, 3))
        children = parent.split(3)
        self.assertEqual(len(children), 3)
        for child in children:
            self.assertEqual((child.time, child.clamp), (Time(1, 1), Time(3, 3)))
            self.assertEqual(child.status, CapabilityStatus.SPLIT)
            self.assertFalse(child.permits(Time(4, 4)))

    def test_split_requires_positive_pieces(self) -> None:
        cap = Capability("A", Time(0, 0), Time(1, 1))
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                cap.split(bad)

    def test_release_blocks_everything(self) -> None:
        cap = Capability("A", Time(1, 1), Time(3, 3))
        released = cap.release()
        self.assertTrue(released.released)
        for t in (Time(1, 1), Time(2, 2), Time(0, 0)):
            self.assertFalse(released.permits(t))

    def test_status_validated(self) -> None:
        with self.assertRaises(ValueError):
            Capability("A", Time(0, 0), Time(1, 1), status="bogus")

    def test_empty_interval_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Capability("A", Time(3, 0), Time(2, 5))


class CapabilityTrackingTests(unittest.TestCase):
    """A small S -> A -> B graph where A holds the capability under test."""

    def setUp(self) -> None:
        self.tracker = ProgressTracker(TimeBounds(Time(0, 0), Time(5, 5)))
        self.tracker.add_edge(Edge("S", "A", (0, 0)))
        self.tracker.add_edge(Edge("A", "B", (1, 0)))

    def _message_to_a(self, time: Time) -> int:
        message_id = self.tracker.add_message(Message("S", "A", time))
        assert message_id is not None
        return message_id

    def test_degrade_via_tracker_persists(self) -> None:
        self.tracker.add_capability("cap", Capability("A", Time(0, 0), Time(5, 5)))
        self.tracker.degrade_capability("cap", "A", clamp=Time(2, 5))
        cap = self.tracker.capability("cap", "A")
        self.assertFalse(cap.permits(Time(3, 0)))
        self.assertTrue(cap.permits(Time(2, 5)))

    def test_split_replaces_parent(self) -> None:
        self.tracker.add_capability("cap", Capability("A", Time(0, 0), Time(5, 5)))
        ids = self.tracker.split_capability("cap", "A", 2)
        self.assertEqual(ids, ("cap/0", "cap/1"))
        with self.assertRaises(Exception):
            self.tracker.capability("cap", "A")
        self.assertEqual(len(self.tracker.capabilities("A")), 2)

    def test_released_capability_derives_nothing(self) -> None:
        self.tracker.add_capability("cap", Capability("A", Time(0, 0), Time(5, 5)))
        self.tracker.release_capability("cap", "A")
        message_id = self._message_to_a(Time(0, 0))
        # The A -> B follow-up at (1, 0) needs A's capability, now released.
        with self.assertRaises(CapabilityViolation):
            self.tracker.settle(message_id)

    def test_settlement_refused_without_entitlement(self) -> None:
        self.tracker.add_capability("cap", Capability("A", Time(0, 0), Time(1, 0)))
        # Message time (1, 0) derives (2, 0), outside the capability clamp.
        message_id = self._message_to_a(Time(1, 0))
        before = self.tracker.unprocessed()
        with self.assertRaises(CapabilityViolation):
            self.tracker.settle(message_id)
        self.assertEqual(self.tracker.unprocessed(), before)
        self.assertEqual(self.tracker.results("B"), ())

    def test_settlement_succeeds_when_entitled(self) -> None:
        self.tracker.add_capability("cap", Capability("A", Time(0, 0), Time(3, 3)))
        message_id = self._message_to_a(Time(1, 0))
        settlement = self.tracker.settle(message_id)
        self.assertEqual(len(settlement.derived), 1)
        self.assertEqual(settlement.derived[0][1].time, Time(2, 0))

    def test_degraded_capability_cannot_be_widened_again(self) -> None:
        self.tracker.add_capability("cap", Capability("A", Time(0, 0), Time(5, 5)))
        with self.assertRaises(ValueError):
            self.tracker.degrade_capability("cap", "A", clamp=Time(6, 6))

    def test_unknown_capability(self) -> None:
        with self.assertRaises(Exception):
            self.tracker.capability("nope", "A")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
