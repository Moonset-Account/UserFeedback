import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway_capacity import (
    EMERGENCY,
    NORMAL,
    Capacity,
    Headroom,
    RequestClass,
    admitted,
    reachable_states,
)


def make_classes():
    a = RequestClass("a", arrival_rate=1, service_rate=1, connections=1, slots=0)
    b = RequestClass("b", arrival_rate=1, service_rate=1, connections=0, slots=1)
    return a, b


class TestReachableStates(unittest.TestCase):
    def test_all_feasible_states_reachable_without_headroom(self):
        a, b = make_classes()
        cap = Capacity(connections=2, slots=2, cost=1)
        states = reachable_states([a, b], cap, Headroom(0, 0))
        expected = {(i, j) for i in range(3) for j in range(3)}
        self.assertEqual(set(states), expected)
        self.assertEqual(states, sorted(states))

    def test_zero_arrival_rate_class_stays_empty(self):
        a, b = make_classes()
        silent = RequestClass(
            "silent", arrival_rate=0, service_rate=1, connections=1, slots=1
        )
        cap = Capacity(connections=3, slots=3, cost=1)
        states = reachable_states([a, b, silent], cap, Headroom(0, 0))
        self.assertTrue(states)
        self.assertTrue(all(s[2] == 0 for s in states))

    def test_headroom_limits_normal_but_not_emergency_occupancy(self):
        normal = RequestClass(
            "web", arrival_rate=2, service_rate=1, connections=1, slots=0
        )
        emergency = RequestClass(
            "emg",
            arrival_rate=1,
            service_rate=1,
            connections=1,
            slots=0,
            kind=EMERGENCY,
        )
        cap = Capacity(connections=2, slots=9, cost=1)
        headroom = Headroom(connections=1, slots=0)
        states = set(reachable_states([normal, emergency], cap, headroom))
        # Normal arrivals need usage + 1 <= 2 - 1, so at most one normal
        # request is ever in flight; emergencies may fill the gateway.
        self.assertEqual(
            states, {(0, 0), (1, 0), (0, 1), (1, 1), (0, 2)}
        )
        self.assertNotIn((2, 0), states)  # unreachable from the empty gateway
        self.assertIn((0, 2), states)  # emergencies ignore the headroom

    def test_oversized_class_never_enters(self):
        a, _ = make_classes()
        huge = RequestClass("huge", arrival_rate=5, service_rate=1, connections=3, slots=0)
        cap = Capacity(connections=2, slots=2, cost=1)
        states = reachable_states([a, huge], cap, Headroom(0, 0))
        self.assertTrue(all(s[1] == 0 for s in states))

    def test_admission_rules_per_class(self):
        normal = RequestClass("n", 1, 1, connections=1, slots=0, kind=NORMAL)
        emergency = RequestClass("e", 1, 1, connections=1, slots=0, kind=EMERGENCY)
        classes = [normal, emergency]
        cap = Capacity(connections=2, slots=9, cost=1)
        headroom = Headroom(connections=1, slots=0)
        # At state (0, 1): one slot of connection capacity in use.
        state = (0, 1)
        self.assertFalse(admitted(state, 0, classes, cap, headroom))  # normal
        self.assertTrue(admitted(state, 1, classes, cap, headroom))  # emergency
        # At state (0, 2) the gateway is full for everyone.
        full = (0, 2)
        self.assertFalse(admitted(full, 0, classes, cap, headroom))
        self.assertFalse(admitted(full, 1, classes, cap, headroom))

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            RequestClass("x", arrival_rate=-1, service_rate=1, connections=1, slots=0)
        with self.assertRaises(ValueError):
            RequestClass("x", arrival_rate=1, service_rate=0, connections=1, slots=0)
        with self.assertRaises(ValueError):
            RequestClass("x", arrival_rate=1, service_rate=1, connections=0, slots=0)
        with self.assertRaises(TypeError):
            RequestClass("x", arrival_rate=0.5, service_rate=1, connections=1, slots=0)
        with self.assertRaises(ValueError):
            Capacity(connections=0, slots=1, cost=1)
        with self.assertRaises(ValueError):
            Headroom(connections=-1, slots=0)


if __name__ == "__main__":
    unittest.main()
