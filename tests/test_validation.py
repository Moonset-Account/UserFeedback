"""Input-validation tests: malformed problems are rejected before searching."""

import unittest
from fractions import Fraction

from sourceattr import AttributionError, attribute, positions, replay

BAND = [0, 5, 10, 15, 20]
COPY = [2, 7]


class ValidationTest(unittest.TestCase):
    def test_band_must_be_integer_sequence_with_two_samples(self):
        with self.assertRaises(AttributionError):
            attribute([1], COPY, start_phases=[0], allowed_steps=[1])
        with self.assertRaises(AttributionError):
            attribute([0, 1.5], COPY, start_phases=[0], allowed_steps=[1])

    def test_copy_must_be_non_empty_integer_sequence(self):
        with self.assertRaises(AttributionError):
            attribute(BAND, [], start_phases=[0], allowed_steps=[1])
        with self.assertRaises(AttributionError):
            attribute(BAND, [1, 2.0], start_phases=[0], allowed_steps=[1])

    def test_phase_candidates_must_be_non_negative_and_non_empty(self):
        with self.assertRaises(AttributionError):
            attribute(BAND, COPY, start_phases=[], allowed_steps=[1])
        with self.assertRaises(AttributionError):
            attribute(
                BAND, COPY, start_phases=[Fraction(-1, 2)],
                allowed_steps=[1],
            )

    def test_steps_must_be_positive(self):
        with self.assertRaises(AttributionError):
            attribute(BAND, COPY, start_phases=[0], allowed_steps=[0])
        with self.assertRaises(AttributionError):
            attribute(BAND, COPY, start_phases=[0], allowed_steps=[-1])

    def test_floats_are_rejected_to_keep_arithmetic_exact(self):
        with self.assertRaises(AttributionError):
            attribute(BAND, COPY, start_phases=[0.5], allowed_steps=[1])
        with self.assertRaises(AttributionError):
            attribute(BAND, COPY, start_phases=[0], allowed_steps=[0.5])

    def test_duplicate_candidates_are_deduplicated(self):
        result = attribute(
            BAND,
            COPY,
            start_phases=[Fraction(1, 5), "1/5"],
            allowed_steps=[1, Fraction(1)],
        )
        # Both spellings describe one candidate each, so one explanation max.
        self.assertLessEqual(len(result.explanations), 1)

    def test_boundaries_must_be_strictly_increasing_copy_indices(self):
        with self.assertRaises(AttributionError):
            attribute(
                BAND, COPY,
                start_phases=[0], allowed_steps=[1],
                segment_boundaries=[1, 1],
            )
        with self.assertRaises(AttributionError):
            attribute(
                BAND, COPY,
                start_phases=[0], allowed_steps=[1],
                segment_boundaries=[2],  # >= copy length 2
            )
        with self.assertRaises(AttributionError):
            attribute(
                BAND, COPY,
                start_phases=[0], allowed_steps=[1],
                segment_boundaries=[0],  # first boundary must exceed start 0
            )

    def test_unknown_rounding_rule_is_rejected(self):
        with self.assertRaises(AttributionError):
            attribute(
                BAND, COPY,
                start_phases=[0], allowed_steps=[1],
                rounding="round_hard",
            )

    def test_disputed_index_outside_copy_is_rejected(self):
        with self.assertRaises(AttributionError):
            attribute(
                BAND, COPY,
                start_phases=[0], allowed_steps=[1],
                disputed_indices=[9],
            )

    def test_invalid_rational_strings_and_tuples_are_rejected(self):
        with self.assertRaises(AttributionError):
            attribute(BAND, COPY, start_phases=["not-a-number"],
                      allowed_steps=[1])
        with self.assertRaises(AttributionError):
            replay(BAND, (1, 0), [1], count=2)  # zero denominator
        with self.assertRaises(AttributionError):
            positions(Fraction(0), [1, 2], count=4)  # not enough steps


if __name__ == "__main__":
    unittest.main()
