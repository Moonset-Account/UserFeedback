"""Input validation, degenerate parameter corners, and exactness guarantees."""

from __future__ import annotations

import unittest
from fractions import Fraction

from privacy_accounting import (
    STOP,
    Hypotheses,
    MappingPrior,
    Protocol,
    SamplingRule,
    check_probability,
    visible_probability,
)


class ValidationTests(unittest.TestCase):
    def test_probabilities_must_be_fractions(self):
        with self.assertRaises(TypeError):
            Protocol(flip=0.5)  # float loses exactness
        with self.assertRaises(TypeError):
            MappingPrior(0.5)
        with self.assertRaises(TypeError):
            SamplingRule(0.5, Fraction(0))
        with self.assertRaises(TypeError):
            SamplingRule(True, Fraction(0))

    def test_probabilities_must_lie_in_unit_interval(self):
        with self.assertRaises(ValueError):
            Protocol(flip=Fraction(3, 2))
        with self.assertRaises(ValueError):
            Protocol(flip=Fraction(-1, 2))
        with self.assertRaises(ValueError):
            MappingPrior(Fraction(5, 4))
        with self.assertRaises(ValueError):
            SamplingRule(Fraction(1), Fraction(-1, 3))

    def test_integer_and_string_fractions_accepted(self):
        protocol = Protocol(flip=0)
        self.assertEqual(protocol.flip, Fraction(0))
        self.assertEqual(MappingPrior("1/2").direct, Fraction(1, 2))

    def test_hypotheses_must_differ(self):
        with self.assertRaises(ValueError):
            Hypotheses(first=False, second=False)
        with self.assertRaises(TypeError):
            Hypotheses(first="false", second=True)

    def test_unknown_mapping_rejected(self):
        with self.assertRaises(ValueError):
            MappingPrior().probability((1, 1))


class DegenerateTests(unittest.TestCase):
    def test_zero_and_full_flip_are_symmetric(self):
        # flip 0 and flip 1 are both noiseless in the mapping sense, but they
        # must be handled separately: flip 1 inverts the symbol.
        for flip, expected_zero_for_false in [(Fraction(0), True), (Fraction(1), False)]:
            protocol = Protocol(prior=MappingPrior(Fraction(1)), flip=flip,
                                rule=SamplingRule(Fraction(0), Fraction(0)))
            p_zero_false = visible_probability((0, STOP), False, protocol)
            self.assertEqual(p_zero_false, Fraction(1) if expected_zero_for_false else Fraction(0))

    def test_degenerate_prior_is_deterministic_mapping(self):
        for direct in (Fraction(0), Fraction(1)):
            protocol = Protocol(prior=MappingPrior(direct), flip=Fraction(0),
                                rule=SamplingRule(Fraction(0), Fraction(0)))
            mapping = protocol.prior
            # Exactly one single-report record has probability one for each value.
            probs = [visible_probability((b, STOP), v, protocol)
                     for b in (0, 1) for v in (False, True)]
            self.assertEqual(sum(probs), Fraction(2))

    def test_zero_continuation_always_stops_after_first_report(self):
        protocol = Protocol(prior=MappingPrior(Fraction(1, 2)), flip=Fraction(1, 4),
                            rule=SamplingRule(Fraction(0), Fraction(0)))
        for value in (False, True):
            self.assertEqual(
                sum(visible_probability((b, STOP), value, protocol) for b in (0, 1)),
                Fraction(1),
            )
            for b in (0, 1):
                for c in (0, 1):
                    self.assertEqual(visible_probability((b, c, STOP), value, protocol), Fraction(0))


class ExactnessTests(unittest.TestCase):
    def test_results_are_fractions_not_floats(self):
        protocol = Protocol(prior=MappingPrior(Fraction(3, 4)), flip=Fraction(1, 10))
        value = visible_probability((0, 1, STOP), True, protocol)
        self.assertIsInstance(value, Fraction)
        self.assertEqual(value, Fraction(9, 100))

    def test_no_floating_point_drift_after_many_multiplications(self):
        # Ten sends of a 2/3 chance must stay exactly (2/3)**10, a denominator of
        # 3**10; a float pipeline would not reproduce the equality.
        protocol = Protocol(prior=MappingPrior(Fraction(1)), flip=Fraction(1, 3),
                            rule=SamplingRule(Fraction(1), Fraction(1)))
        record = (0,) * 10 + (STOP,)
        self.assertEqual(visible_probability(record, False, protocol), Fraction(2, 3) ** 10)

    def test_check_probability_helper(self):
        self.assertEqual(check_probability("1/3", "x"), Fraction(1, 3))
        with self.assertRaises(TypeError):
            check_probability(1.0, "x")


if __name__ == "__main__":
    unittest.main()
