import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway_capacity import (
    EMERGENCY,
    Capacity,
    Headroom,
    RequestClass,
    evaluate_capacity,
    select_configuration,
)


def make_problem():
    classes = [
        RequestClass("web", arrival_rate=2, service_rate=1, connections=1, slots=0),
        RequestClass(
            "emg", arrival_rate=1, service_rate=1, connections=1, slots=0, kind=EMERGENCY
        ),
    ]
    headroom = Headroom(connections=1, slots=0)
    candidates = [
        Capacity(connections=2, slots=9, cost=3, label="small"),
        Capacity(connections=3, slots=9, cost=5, label="mid"),
        Capacity(connections=4, slots=9, cost=9, label="big"),
    ]
    return classes, candidates, headroom


class TestSelection(unittest.TestCase):
    def test_cheapest_feasible_configuration_is_chosen(self):
        classes, candidates, headroom = make_problem()
        # Hand-computed for the small capacity: web 9/11, emg 3/11.
        small = evaluate_capacity(classes, candidates[0], headroom)
        self.assertEqual(small.blocking["web"], Fraction(9, 11))
        self.assertEqual(small.blocking["emg"], Fraction(3, 11))
        mid = evaluate_capacity(classes, candidates[1], headroom)
        # Mid strictly improves web blocking, so targets set at mid's level
        # reject the cheaper small capacity.
        self.assertLess(mid.blocking["web"], small.blocking["web"])
        targets = {"web": mid.blocking["web"], "emg": mid.blocking["emg"]}
        sel = select_configuration(classes, candidates, targets, headroom)
        self.assertIsNotNone(sel.chosen)
        self.assertEqual(sel.chosen.capacity.label, "mid")
        self.assertEqual(len(sel.results), 3)
        self.assertFalse(sel.results[0].feasible)
        self.assertIn("web", sel.results[0].violations)
        self.assertTrue(sel.results[1].feasible)
        self.assertTrue(sel.results[2].feasible)

    def test_no_feasible_candidate_returns_none(self):
        classes, candidates, headroom = make_problem()
        targets = {"web": 0, "emg": 0}
        sel = select_configuration(classes, candidates, targets, headroom)
        self.assertIsNone(sel.chosen)
        self.assertTrue(all(not r.feasible for r in sel.results))

    def test_per_class_targets_are_enforced_independently(self):
        classes, candidates, headroom = make_problem()
        big = evaluate_capacity(classes, candidates[2], headroom)
        mid = evaluate_capacity(classes, candidates[1], headroom)
        self.assertLess(big.blocking["emg"], mid.blocking["emg"])
        # Emergency target that only the big capacity meets.
        targets = {"web": 1, "emg": big.blocking["emg"]}
        sel = select_configuration(classes, candidates, targets, headroom)
        self.assertIsNotNone(sel.chosen)
        self.assertEqual(sel.chosen.capacity.label, "big")
        self.assertIn("emg", sel.results[1].violations)

    def test_cost_tie_broken_deterministically(self):
        classes, _, headroom = make_problem()
        candidates = [
            Capacity(connections=4, slots=9, cost=5, label="wide"),
            Capacity(connections=3, slots=9, cost=5, label="narrow"),
        ]
        targets = {"web": 1, "emg": 1}  # everything feasible
        first = select_configuration(classes, candidates, targets, headroom)
        second = select_configuration(classes, candidates, targets, headroom)
        self.assertEqual(first.chosen.capacity.label, "narrow")  # smaller capacity wins
        self.assertEqual(first.chosen.capacity, second.chosen.capacity)

    def test_rational_targets_are_exact(self):
        classes, candidates, headroom = make_problem()
        small = evaluate_capacity(classes, candidates[0], headroom)
        # Target exactly at the small capacity's web blocking admits it;
        # one unit less rejects it.  Exact rational comparison, no epsilon.
        exact = {"web": small.blocking["web"], "emg": 1}
        sel_ok = select_configuration(classes, candidates[:1], exact, headroom)
        self.assertIsNotNone(sel_ok.chosen)
        tighter = {"web": small.blocking["web"] - Fraction(1, 10**9), "emg": 1}
        sel_no = select_configuration(classes, candidates[:1], tighter, headroom)
        self.assertIsNone(sel_no.chosen)

    def test_target_validation(self):
        classes, candidates, headroom = make_problem()
        with self.assertRaises(ValueError):
            select_configuration(classes, candidates, {"web": 1}, headroom)
        with self.assertRaises(ValueError):
            select_configuration(
                classes, candidates, {"web": 1, "emg": 1, "ghost": 0}, headroom
            )
        with self.assertRaises(ValueError):
            select_configuration(
                classes, candidates, {"web": 2, "emg": 1}, headroom
            )

    def test_every_returned_evaluation_conserves_probability(self):
        classes, candidates, headroom = make_problem()
        targets = {"web": 1, "emg": 1}
        sel = select_configuration(classes, candidates, targets, headroom)
        for result in sel.results:
            self.assertTrue(result.evaluation.verify_conservation())


if __name__ == "__main__":
    unittest.main()
