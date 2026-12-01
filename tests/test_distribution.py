"""Exact whole-card distribution enumeration and marginal diagnostics."""

import sys
import unittest
from fractions import Fraction as F
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.distribution import (
    build_card_distribution,
    build_joint_card_distribution,
    distribution_mass,
    position_marginals,
)
from card_reviewer.io import mandated_leak_rule, sound_vcs_rule
from card_reviewer.model import GenerationRule, PixelRule


def _flat(block_choices):
    return tuple(bit for block in block_choices for bit in block)


class TestMandatedRuleExactDistributions(unittest.TestCase):
    """Hand-computed distributions for the task's cross-check rule."""

    def setUp(self):
        self.rule = mandated_leak_rule()
        self.assertEqual(self.rule.n_pixels, 2)
        self.assertEqual(self.rule.microcells, 2)

    def test_card_a_distributions_match_hand_calculation(self):
        dx = build_card_distribution(self.rule, (0, 0), "A")
        dy = build_card_distribution(self.rule, (0, 1), "A")
        self.assertEqual(
            dx,
            {
                (1, 0, 1, 0): F(1, 2),  # pi = identity
                (0, 1, 0, 1): F(1, 2),  # pi = swap
            },
        )
        self.assertEqual(
            dy,
            {
                (1, 0, 0, 1): F(1, 2),
                (0, 1, 1, 0): F(1, 2),
            },
        )
        self.assertEqual(distribution_mass(dx), F(1))
        self.assertEqual(distribution_mass(dy), F(1))

    def test_card_b_distributions_also_differ(self):
        dx = build_card_distribution(self.rule, (0, 0), "B")
        dy = build_card_distribution(self.rule, (0, 1), "B")
        self.assertEqual(set(dx), {(1, 0, 1, 0), (0, 1, 0, 1)})
        self.assertEqual(set(dy), {(1, 0, 0, 1), (0, 1, 1, 0)})
        for dist in (dx, dy):
            self.assertEqual(distribution_mass(dist), F(1))
            for p in dist.values():
                self.assertIsInstance(p, F)

    def test_joint_distribution_is_exact_and_normalized(self):
        joint = build_joint_card_distribution(self.rule, (0, 1))
        self.assertEqual(sum(joint.values(), F(0)), F(1))
        self.assertEqual(len(joint), 2)
        # Every joint outcome has probability exactly 1/2.
        self.assertEqual(set(joint.values()), {F(1, 2)})

    def test_every_single_cell_marginal_is_half(self):
        """The property the task demands for the cross-check rule."""
        for pattern in ((0, 0), (0, 1)):
            for custodian in ("A", "B"):
                dist = build_card_distribution(self.rule, pattern, custodian)
                marginals = position_marginals(dist, 4)
                self.assertEqual(
                    marginals, [F(1, 2), F(1, 2), F(1, 2), F(1, 2)],
                    msg=f"pattern={pattern} custodian={custodian}",
                )

    def test_independent_per_cell_permutation_makes_distributions_equal(self):
        """Same candidate tables, but permutation drawn per pixel: the leak
        disappears because each block orientation is randomized independently."""
        rule_ind = GenerationRule(
            pixel_rules=self.rule.pixel_rules,
            width=2,
            permutation_mode="independent",
            permutations=[[0, 1], [1, 0]],
            permutation_weights=["1/2", "1/2"],
            name="mandated-rule-independent-twin",
        )
        block_options = [(1, 0), (0, 1)]
        expected = {
            _flat(combo): F(1, 4) for combo in product(block_options, repeat=2)
        }
        for custodian in ("A", "B"):
            dx = build_card_distribution(rule_ind, (0, 0), custodian)
            dy = build_card_distribution(rule_ind, (0, 1), custodian)
            self.assertEqual(dx, expected)
            self.assertEqual(dy, expected)
            self.assertEqual(position_marginals(dx, 4), [F(1, 2)] * 4)

    def test_single_pixel_shared_and_independent_coincide(self):
        rule = GenerationRule(
            [
                PixelRule(
                    {
                        0: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
                        1: [{"weight": 1, "card_a": [0, 1], "card_b": [1, 0]}],
                    }
                )
            ],
            width=1,
            permutation_mode="shared",
            permutations=[[0, 1], [1, 0]],
            permutation_weights=["1/2", "1/2"],
        )
        shared = build_card_distribution(rule, (0,), "A")
        rule.permutation_mode = "independent"
        independent = build_card_distribution(rule, (0,), "A")
        self.assertEqual(shared, independent)


class TestSoundRuleDistributionProperties(unittest.TestCase):
    def test_weighted_independent_rule_is_pattern_independent_for_both_cards(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=6, width=3, weighted=True)
        zero = (0,) * 6
        zero_a = build_card_distribution(rule, zero, "A")
        zero_b = build_card_distribution(rule, zero, "B")
        for value in range(1 << 6):
            pattern = tuple((value >> k) & 1 for k in range(5, -1, -1))
            self.assertEqual(
                build_card_distribution(rule, pattern, "A"), zero_a,
                msg=f"card A differs for pattern {pattern}",
            )
            self.assertEqual(
                build_card_distribution(rule, pattern, "B"), zero_b,
                msg=f"card B differs for pattern {pattern}",
            )
        # Each card is uniform over the 2^6 block-orientation observations.
        self.assertEqual(len(zero_a), 1 << 6)
        self.assertTrue(all(p == F(1, 1 << 6) for p in zero_a.values()))

    def test_biased_exact_weights_propagate(self):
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
            permutations=[[0, 1]],  # identity only: weights are the only randomness
            permutation_weights=[1],
        )
        d0 = build_card_distribution(rule, (0,), "A")
        d1 = build_card_distribution(rule, (1,), "A")
        self.assertEqual(d0, {(1, 0): F(1, 3), (0, 1): F(2, 3)})
        self.assertEqual(d1, {(1, 0): F(2, 3), (0, 1): F(1, 3)})


if __name__ == "__main__":
    unittest.main(verbosity=2)
