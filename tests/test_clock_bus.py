"""Tests for the controllable clock and ordered message bus."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adj_sync.clock import ControlledClock
from adj_sync.bus import MessageBus
from adj_sync.model import Summary


class ClockTests(unittest.TestCase):
    def test_monotonic_advance_and_set(self):
        clock = ControlledClock()
        self.assertEqual(clock.now, 0)
        self.assertEqual(clock.advance(3), 3)
        self.assertEqual(clock.advance(), 4)
        self.assertEqual(clock.set(10), 10)
        with self.assertRaises(ValueError):
            clock.advance(-1)
        with self.assertRaises(ValueError):
            clock.set(9)

    def test_start_must_be_non_negative(self):
        with self.assertRaises(ValueError):
            ControlledClock(start=-1)


class BusOrderingTests(unittest.TestCase):
    def setUp(self):
        self.clock = ControlledClock()
        self.bus = MessageBus(self.clock)
        self.bus.dispatcher = lambda env: None
        self.bus.add_link("A", "B")

    def test_enqueue_order_and_due_order(self):
        m1 = self.bus.send("A", "B", Summary(), delay=0, note="first")
        self.clock.advance(1)
        m2 = self.bus.send("A", "B", Summary(), delay=0, note="second")
        self.clock.advance(5)
        m3 = self.bus.send("A", "B", Summary(), delay=2, note="delayed")
        # m3 is due at tick 7 (born 6 + delay 2); clock is at 6 now.
        self.clock.set(6)
        due = self.bus.due()
        self.assertEqual([e.id for e in due], [m1.id, m2.id])
        self.clock.advance(1)  # now 7: m3 becomes due only at tick 8
        self.assertEqual([e.id for e in self.bus.due()], [m1.id, m2.id])
        self.clock.advance(1)  # now 8
        self.assertEqual([e.id for e in self.bus.due()], [m1.id, m2.id, m3.id])

    def test_pump_delivers_in_order_and_counts(self):
        seen = []
        self.bus.dispatcher = lambda env: seen.append(env.id)
        ids = [self.bus.send("A", "B", Summary()).id for _ in range(3)]
        n = self.bus.pump()
        self.assertEqual(n, 3)
        self.assertEqual(seen, ids)
        self.assertEqual(self.bus.pump(), 0)

    def test_link_down_blocks_delivery_until_restored(self):
        m = self.bus.send("A", "B", Summary())
        self.bus.set_link("A", "B", False)
        self.assertEqual(self.bus.due(), [])
        self.assertEqual(len(self.bus.blocked_messages()), 1)
        # Explicit deliver bypasses link state (scripted release).
        self.bus.deliver(m.id)
        self.assertTrue(self.bus.get(m.id).delivered)

    def test_cancel_keeps_message_from_pump(self):
        delivered = []
        self.bus.dispatcher = lambda env: delivered.append(env.id)
        m1 = self.bus.send("A", "B", Summary())
        m2 = self.bus.send("A", "B", Summary())
        self.assertTrue(self.bus.cancel(m1.id))
        self.bus.pump()
        self.assertEqual(delivered, [m2.id])
        self.assertTrue(self.bus.get(m1.id).cancelled)
        self.assertFalse(self.bus.cancel(m2.id))  # already delivered

    def test_deliver_unknown_and_double_deliver_errors(self):
        m = self.bus.send("A", "B", Summary())
        with self.assertRaises(KeyError):
            self.bus.deliver("m-does-not-exist")
        self.bus.deliver(m.id)
        with self.assertRaises(RuntimeError):
            self.bus.deliver(m.id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
