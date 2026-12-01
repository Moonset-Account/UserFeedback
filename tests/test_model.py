"""Tests for exact weight parsing, pattern coercion and rule validation."""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.errors import RequestValidationError, RuleValidationError
from card_reviewer.model import (
    Candidate,
    GenerationRule,
    PixelRule,
    RegistrationOffset,
    coerce_bits,
    parse_exact_fraction,
)


class TestExactFractionParsing(unittest.TestCase):
    def test_accepted_forms(self):
        self.assertEqual(parse_exact_fraction("1/2"), Fraction(1, 2))
        self.assertEqual(parse_exact_fraction(" 1 / 3 "), Fraction(1, 3))
        self.assertEqual(parse_exact_fraction("0.25"), Fraction(1, 4))
        self.assertEqual(parse_exact_fraction(2), Fraction(2, 1))
        self.assertEqual(parse_exact_fraction([1, 3]), Fraction(1, 3))
        self.assertEqual(parse_exact_fraction((2, 5)), Fraction(2, 5))
        self.assertEqual(parse_exact_fraction(Fraction(3, 7)), Fraction(3, 7))

    def test_rejected_forms(self):
        with self.assertRaises(RuleValidationError):
            parse_exact_fraction("not-a-fraction")
        with self.assertRaises(RuleValidationError):
            parse_exact_fraction([1, 0])
        with self.assertRaises(RuleValidationError):
            parse_exact_fraction(True)  # bool is not a rational weight


class TestPatternCoercion(unittest.TestCase):
    def test_string_and_sequence(self):
        self.assertEqual(coerce_bits("1010"), (1, 0, 1, 0))
        self.assertEqual(coerce_bits(" 1 0 "), (1, 0))
        self.assertEqual(coerce_bits([1, 0, 0, 1]), (1, 0, 0, 1))
        self.assertEqual(coerce_bits((True, False)), (1, 0))

    def test_row_mapping(self):
        self.assertEqual(
            coerce_bits({"rows": ["10", "01"]}), (1, 0, 0, 1)
        )
        self.assertEqual(coerce_bits({"bits": [1, 1, 0]}), (1, 1, 0))

    def test_length_and_alphabet_validation(self):
        with self.assertRaises(RequestValidationError):
            coerce_bits("101", length=4)
        with self.assertRaises(RequestValidationError):
            coerce_bits("120")
        with self.assertRaises(RequestValidationError):
            coerce_bits([1, 2])


def _good_tables():
    return {
        0: [{"weight": "1/2", "card_a": [1, 0], "card_b": [1, 0]},
            {"weight": "1/2", "card_a": [0, 1], "card_b": [0, 1]}],
        1: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
    }


class TestRuleValidation(unittest.TestCase):
    def test_valid_rule_builds(self):
        rule = GenerationRule([PixelRule(_good_tables())], width=1)
        self.assertEqual(rule.n_pixels, 1)
        self.assertEqual(rule.microcells, 2)
        # default permutation set is all m! permutations, uniform
        self.assertEqual(rule.permutations, ((0, 1), (1, 0)))
        self.assertEqual(rule.permutation_weights, (Fraction(1, 2), Fraction(1, 2)))

    def test_candidate_range_and_length(self):
        with self.assertRaises(RuleValidationError):
            Candidate(weight=3, card_a=[1, 0], card_b=[0, 1])
        with self.assertRaises(RuleValidationError):
            Candidate(weight=1, card_a=[1, 0], card_b=[1])
        with self.assertRaises(RuleValidationError):
            Candidate(weight=1, card_a=[1, 2], card_b=[0, 1])

    def test_missing_colour_table(self):
        with self.assertRaises(RuleValidationError):
            PixelRule({0: [{"weight": 1, "card_a": [1], "card_b": [1]}]})

    def test_weights_must_sum_to_one_exactly(self):
        bad = {
            0: [{"weight": "1/3", "card_a": [1, 0], "card_b": [1, 0]},
                {"weight": "1/3", "card_a": [0, 1], "card_b": [0, 1]}],
            1: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
        }
        with self.assertRaises(RuleValidationError):
            PixelRule(bad)

    def test_inconsistent_microcell_counts_across_pixels(self):
        r1 = PixelRule(_good_tables())
        r2 = PixelRule(
            {
                0: [{"weight": 1, "card_a": [1, 1, 0], "card_b": [0, 0, 1]}],
                1: [{"weight": 1, "card_a": [1, 0, 1], "card_b": [0, 1, 0]}],
            }
        )
        with self.assertRaises(RuleValidationError):
            GenerationRule([r1, r2], width=2)

    def test_width_must_divide_pixel_count(self):
        rules = [PixelRule(_good_tables()), PixelRule(_good_tables())]
        with self.assertRaises(RuleValidationError):
            GenerationRule(rules, width=3)

    def test_bad_permutation_and_weights(self):
        with self.assertRaises(RuleValidationError):
            GenerationRule(
                [PixelRule(_good_tables())],
                permutations=[[0, 2], [1, 0]],  # not a permutation of 0..1
            )
        with self.assertRaises(RuleValidationError):
            GenerationRule(
                [PixelRule(_good_tables())],
                permutations=[[0, 1], [1, 0]],
                permutation_weights=["1/2", "1/3"],
            )
        with self.assertRaises(RuleValidationError):
            GenerationRule([PixelRule(_good_tables())], permutation_mode="maybe")

    def test_offset_units(self):
        off = RegistrationOffset(1, -2, "microcell")
        self.assertEqual(off.effective_shift(2), (1, -2))
        off_px = RegistrationOffset(1, 1, "pixel")
        self.assertEqual(off_px.effective_shift(2), (2, 1))
        with self.assertRaises(RequestValidationError):
            RegistrationOffset(0, 0, "nonsense")


if __name__ == "__main__":
    unittest.main(verbosity=2)
