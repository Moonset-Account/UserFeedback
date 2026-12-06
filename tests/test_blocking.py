import os
import sys
import unittest
from fractions import Fraction
from math import factorial

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway_capacity import (
    EMERGENCY,
    Capacity,
    Headroom,
    RequestClass,
    evaluate_capacity,
)


def erlang_b(rho: Fraction, c: int) -> Fraction:
    terms = [rho**k / factorial(k) for k in range(c + 1)]
    return terms[-1] / sum(terms)


class TestBlockingProbabilities(unittest.TestCase):
    def test_single_class_matches_erlang_b(self):
        cls = RequestClass("voip", arrival_rate=2, service_rate=1, connections=1, slots=0)
        cap = Capacity(connections=3, slots=5, cost=1)
        ev = evaluate_capacity([cls], cap)
        expected = erlang_b(Fraction(2), 3)
        self.assertEqual(expected, Fraction(4, 19))
        self.assertEqual(ev.blocking["voip"], expected)
        self.assertEqual(ev.mean_connections, Fraction(2) * (1 - expected))
        self.assertEqual(ev.mean_slots, 0)

    def test_complete_sharing_matches_product_form(self):
        a = RequestClass("a", arrival_rate=1, service_rate=2, connections=1, slots=0)
        b = RequestClass("b", arrival_rate=3, service_rate=1, connections=0, slots=1)
        cap = Capacity(connections=2, slots=2, cost=1)
        ev = evaluate_capacity([a, b], cap)
        rho = [Fraction(1, 2), Fraction(3)]
        raw = {}
        total = Fraction(0)
        for na in range(3):
            for nb in range(3):
                w = rho[0] ** na / factorial(na) * rho[1] ** nb / factorial(nb)
                raw[(na, nb)] = w
                total += w
        self.assertEqual(len(ev.weights), 9)
        for sw in ev.weights:
            self.assertEqual(sw.weight, raw[sw.state] / total)
        # Class a is blocked exactly when both connections are busy.
        self.assertEqual(
            ev.blocking["a"],
            sum(raw[(2, nb)] for nb in range(3)) / total,
        )

    def test_headroom_blocks_normal_class_hand_computed(self):
        # Capacity 1 connection, headroom 1: the normal class can never be
        # admitted; the emergency class sees a plain M/M/1/1 system.
        normal = RequestClass("web", arrival_rate=3, service_rate=2, connections=1, slots=0)
        emergency = RequestClass(
            "emg", arrival_rate=1, service_rate=1, connections=1, slots=0, kind=EMERGENCY
        )
        cap = Capacity(connections=1, slots=100, cost=1)
        ev = evaluate_capacity([normal, emergency], cap, Headroom(connections=1))
        self.assertEqual({w.state for w in ev.weights}, {(0, 0), (0, 1)})
        self.assertEqual(ev.blocking["web"], 1)
        self.assertEqual(ev.blocking["emg"], Fraction(1, 2))
        self.assertEqual(ev.mean_connections, Fraction(1, 2))

    def test_headroom_two_classes_hand_computed(self):
        # Capacity 2 connections, headroom 1.  Reachable states:
        # (0,0) (1,0) (0,1) (1,1) (0,2).  Solving the balance equations by
        # hand gives weights proportional to (6, 8, 10, 4, 5) / 33.
        normal = RequestClass("web", arrival_rate=2, service_rate=1, connections=1, slots=0)
        emergency = RequestClass(
            "emg", arrival_rate=1, service_rate=1, connections=1, slots=0, kind=EMERGENCY
        )
        cap = Capacity(connections=2, slots=9, cost=1)
        ev = evaluate_capacity([normal, emergency], cap, Headroom(connections=1))
        expected = {
            (0, 0): Fraction(2, 11),
            (1, 0): Fraction(8, 33),
            (0, 1): Fraction(10, 33),
            (1, 1): Fraction(4, 33),
            (0, 2): Fraction(5, 33),
        }
        self.assertEqual({w.state: w.weight for w in ev.weights}, expected)
        # Normal arrivals are admitted only in state (0, 0).
        self.assertEqual(ev.blocking["web"], Fraction(9, 11))
        # Emergencies are blocked in states (1, 1) and (0, 2).
        self.assertEqual(ev.blocking["emg"], Fraction(3, 11))

    def test_probability_conservation_and_balance(self):
        classes = [
            RequestClass("web", arrival_rate="3/2", service_rate=1, connections=1, slots=1),
            RequestClass("batch", arrival_rate="1/3", service_rate="2/5", connections=2, slots=1),
            RequestClass(
                "emg", arrival_rate=2, service_rate=3, connections=1, slots=2, kind=EMERGENCY
            ),
        ]
        cap = Capacity(connections=4, slots=4, cost=1)
        ev = evaluate_capacity(classes, cap, Headroom(connections=1, slots=1))
        self.assertEqual(ev.total_probability(), 1)
        self.assertTrue(all(r == 0 for r in ev.balance_residuals().values()))
        self.assertTrue(ev.verify_conservation())
        for name in ("web", "batch", "emg"):
            self.assertTrue(0 <= ev.blocking[name] <= 1)
        # The emergency class must be admitted at least as often as the
        # normal classes competing for the same resources.
        self.assertLessEqual(ev.blocking["emg"], ev.blocking["web"])

    def test_oversized_class_is_always_blocked(self):
        a = RequestClass("a", arrival_rate=1, service_rate=1, connections=1, slots=0)
        huge = RequestClass("huge", arrival_rate=5, service_rate=1, connections=3, slots=0)
        cap = Capacity(connections=2, slots=2, cost=1)
        ev = evaluate_capacity([a, huge], cap)
        self.assertEqual(ev.blocking["huge"], 1)
        self.assertEqual(ev.blocking["a"], erlang_b(Fraction(1), 2))

    def test_zero_arrival_rate_class_evaluates(self):
        a = RequestClass("a", arrival_rate=1, service_rate=1, connections=1, slots=0)
        silent = RequestClass("silent", arrival_rate=0, service_rate=1, connections=1, slots=0)
        cap = Capacity(connections=2, slots=2, cost=1)
        ev = evaluate_capacity([a, silent], cap)
        self.assertTrue(all(w.state[1] == 0 for w in ev.weights))
        self.assertEqual(ev.total_probability(), 1)
        self.assertTrue(0 <= ev.blocking["silent"] <= 1)

    def test_same_mean_occupancy_but_different_blocking(self):
        # Two mirror-image capacities with identical total mean occupancy
        # (13/10 requests in flight) but per-class blocking of 1/2 vs 1/5.
        a = RequestClass("a", arrival_rate=1, service_rate=1, connections=1, slots=0)
        b = RequestClass("b", arrival_rate=1, service_rate=1, connections=0, slots=1)
        ev1 = evaluate_capacity([a, b], Capacity(1, 2, cost=1))
        ev2 = evaluate_capacity([a, b], Capacity(2, 1, cost=1))
        self.assertEqual(ev1.blocking["a"], Fraction(1, 2))
        self.assertEqual(ev1.blocking["b"], Fraction(1, 5))
        self.assertEqual(ev2.blocking["a"], Fraction(1, 5))
        self.assertEqual(ev2.blocking["b"], Fraction(1, 2))
        mean1 = ev1.mean_connections + ev1.mean_slots
        mean2 = ev2.mean_connections + ev2.mean_slots
        self.assertEqual(mean1, mean2)
        self.assertEqual(mean1, Fraction(13, 10))
        self.assertNotEqual(ev1.blocking["a"], ev2.blocking["a"])

    def test_evaluation_is_reproducible(self):
        classes = [
            RequestClass("web", arrival_rate="7/4", service_rate=2, connections=1, slots=1),
            RequestClass(
                "emg", arrival_rate=1, service_rate=1, connections=2, slots=1, kind=EMERGENCY
            ),
        ]
        cap = Capacity(connections=3, slots=3, cost=1)
        headroom = Headroom(connections=1, slots=0)
        ev1 = evaluate_capacity(classes, cap, headroom)
        ev2 = evaluate_capacity(classes, cap, headroom)
        self.assertEqual(ev1.weights, ev2.weights)
        self.assertEqual(ev1.blocking, ev2.blocking)


if __name__ == "__main__":
    unittest.main()
