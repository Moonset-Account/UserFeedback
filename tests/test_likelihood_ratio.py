"""Likelihood ratios, and the zero / unreachable distinction."""

from __future__ import annotations

import unittest
from fractions import Fraction

from privacy_accounting import (
    STOP,
    Hypotheses,
    MappingPrior,
    Protocol,
    SamplingRule,
    UndefinedRatio,
    UnreachableRecord,
    likelihood_ratio,
    visible_probability,
)
from privacy_accounting.accounting import classify_visible

from helpers import full_budget, small_protocol, stop_on_zero, stop_on_one


class LikelihoodRatioTests(unittest.TestCase):
    def test_hand_ratio(self):
        # P(1|second)/P(1|first) = (7/10)/(3/10) = 7/3.
        self.assertEqual(likelihood_ratio((1, STOP), small_protocol()), Fraction(7, 3))

    def test_ratio_is_reciprocal_when_hypotheses_swapped(self):
        swapped = Protocol(
            prior=MappingPrior(Fraction(3, 4)),
            flip=Fraction(1, 10),
            rule=stop_on_one(),
            hypotheses=Hypotheses(first=True, second=False),
        )
        self.assertEqual(likelihood_ratio((1, STOP), swapped), Fraction(3, 7))

    def test_symmetric_record_has_unit_ratio(self):
        # P(0,1|value) is the same for both values when prior is fair and the
        # record contains one of each symbol, so the ratio is 1.
        protocol = small_protocol(direct=Fraction(1, 2), flip=Fraction(1, 4))
        self.assertEqual(likelihood_ratio((0, 1, STOP), protocol), Fraction(1))

    def test_both_zero_raises_unreachable(self):
        protocol = small_protocol(rule=full_budget())
        with self.assertRaises(UnreachableRecord):
            likelihood_ratio((0, STOP), protocol)

    def test_one_side_zero_raises_undefined(self):
        # Deterministic direct mapping, no flip: 0 means first, 1 means second.
        protocol = Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(0),
                            rule=SamplingRule(Fraction(0), Fraction(0)))
        with self.assertRaises(UndefinedRatio) as caught:
            likelihood_ratio((1, STOP), protocol)
        self.assertEqual(caught.exception.zero_side, "first")
        self.assertEqual(caught.exception.direction, "second_over_first")
        self.assertEqual(caught.exception.nonzero_value, Fraction(1))

        with self.assertRaises(UndefinedRatio) as caught:
            likelihood_ratio((0, STOP), protocol)
        self.assertEqual(caught.exception.zero_side, "second")


class ClassifierTests(unittest.TestCase):
    def test_classes(self):
        reachable = small_protocol()
        self.assertEqual(classify_visible((1, STOP), reachable)["kind"], "reachable")
        self.assertEqual(
            classify_visible((0, STOP), reachable)["kind"], "unreachable"
        )

        deterministic = Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(0),
                                 rule=SamplingRule(Fraction(0), Fraction(0)))
        self.assertEqual(
            classify_visible((1, STOP), deterministic)["kind"], "one_side_zero"
        )
        self.assertEqual(
            classify_visible((0, STOP), deterministic)["kind"], "one_side_zero"
        )
        self.assertEqual(
            classify_visible((0, 1, STOP), deterministic)["kind"], "unreachable"
        )

    def test_classifier_probabilities_agree_with_direct_calls(self):
        protocol = small_protocol(direct=Fraction(2, 5), flip=Fraction(3, 10))
        info = classify_visible((0, 1, STOP), protocol)
        self.assertEqual(info["p_first"], visible_probability((0, 1, STOP), False, protocol))
        self.assertEqual(info["p_second"], visible_probability((0, 1, STOP), True, protocol))
        self.assertEqual(info["likelihood_ratio"], info["p_second"] / info["p_first"])


class StopMarkerTests(unittest.TestCase):
    def test_stop_marker_is_part_of_the_visible_result(self):
        # stop_on_zero vs stop_on_one make the same symbol sequence terminate at
        # different places; the two rules must not be interchangeable.
        zeros = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(1, 3),
                         rule=stop_on_zero())
        ones = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(1, 3),
                        rule=stop_on_one())
        self.assertGreater(visible_probability((0, STOP), True, zeros), 0)
        self.assertEqual(visible_probability((0, STOP), True, ones), Fraction(0))
        self.assertGreater(visible_probability((1, STOP), True, ones), 0)
        self.assertEqual(visible_probability((1, STOP), True, zeros), Fraction(0))

    def test_dropping_the_stop_is_a_structural_error(self):
        with self.assertRaises(ValueError):
            visible_probability((0, 1), False, small_protocol())


if __name__ == "__main__":
    unittest.main()
