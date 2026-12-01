"""Tests for the security-review public API and comparison semantics."""

import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.io import sound_vcs_rule
from card_reviewer.model import ComparisonItem, GenerationRule, PixelRule, RegistrationOffset
from card_reviewer.review import compare_patterns, review_rule


class TestComparisonApi(unittest.TestCase):
    def test_identical_patterns_are_equal(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=2, width=2)
        result = compare_patterns(rule, (0, 1), (0, 1), custodian="A")
        self.assertTrue(result.equal)
        self.assertIsNone(result.witness)
        self.assertEqual(result.difference_count, 0)

    def test_biased_weight_pair_witness_both_probabilities(self):
        rule = GenerationRule(
            [
                PixelRule(
                    {
                        0: [
                            {"weight": "1/3", "card_a": [1, 0], "card_b": [1, 0]},
                            {"weight": "2/3", "card_a": [0, 1], "card_b": [0, 1]},
                        ],
                        1: [
                            {"weight": "2/3", "card_a": [1, 0], "card_b": [1, 0]},
                            {"weight": "1/3", "card_a": [0, 1], "card_b": [0, 1]},
                        ],
                    }
                )
            ],
            width=1,
            permutations=[[0, 1]],
            permutation_weights=[1],
        )
        result = compare_patterns(rule, (0,), (1,), custodian="A")
        self.assertFalse(result.equal)
        self.assertEqual(result.difference_count, 2)
        # Lexicographically smallest max-gap observation is (0,1):
        # P_x = 2/3 (white table's second candidate), P_y = 1/3.
        self.assertEqual(result.witness.observation, (0, 1))
        self.assertEqual(result.witness.probability_x, F(2, 3))
        self.assertEqual(result.witness.probability_y, F(1, 3))

    def test_review_rule_accepts_tuple_and_dict_items(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=2, width=2)
        report = review_rule(
            rule,
            [
                ((0, 0), (1, 1)),
                {"x": "01", "y": "10", "name": "dict-item"},
                ComparisonItem((0, 1), (1, 0), "ci-item"),
            ],
            check_reconstruction=False,
        )
        self.assertEqual(len(report.items), 3)
        self.assertTrue(report.security_ok)
        self.assertEqual(report.items[1].name, "dict-item")

    def test_invalid_arguments(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=2, width=2)
        with self.assertRaises(ValueError):
            review_rule(rule, [], check_reconstruction=False)
        with self.assertRaises(ValueError):
            review_rule(
                rule, [ComparisonItem((0, 0), (0, 1))],
                custodians=("A", "C"), check_reconstruction=False,
            )
        with self.assertRaises(ValueError):
            compare_patterns(rule, (0,), (0, 1))  # wrong length

    def test_report_accepted_requires_both_security_and_reconstruction(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=2, width=2)
        # Security passes; reconstruction with an impossible threshold fails.
        report = review_rule(
            rule,
            [ComparisonItem((0, 0), (1, 1))],
            offsets=[RegistrationOffset(0, 0)],
            threshold=0,  # every stacked count >= 0 -> everything decodes black
            images=[(0, 0)],
        )
        self.assertTrue(report.security_ok)
        self.assertFalse(report.reconstruction_ok)
        self.assertFalse(report.accepted)


class TestAllPatternPairsCorpus(unittest.TestCase):
    """A corpus of allowed comparisons over N<=6 binary patterns."""

    def test_all_vs_allwhite_for_n6_independent_sound_rule(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=6, width=3, weighted=True)
        comparisons = [
            ComparisonItem((0,) * 6, tuple((v >> k) & 1 for k in range(5, -1, -1)),
                           name=f"vs-{v:06b}")
            for v in range(1, 64)
        ]
        report = review_rule(rule, comparisons, check_reconstruction=False)
        self.assertEqual(len(report.items), 63)
        self.assertTrue(report.security_ok)
        for item in report.items:
            self.assertTrue(item.equal)
            self.assertTrue(item.results["A"].equal)
            self.assertTrue(item.results["B"].equal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
