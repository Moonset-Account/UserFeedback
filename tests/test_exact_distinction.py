"""Exact integer distinction of close schemes.

The optimizer never ranks marginal gains with a floating-point decision:
close pairs are resolved by exact integer cross multiplication.  These tests
pin concrete near-tie marginal pairs (found by local synthetic search) and
curated budget/count instances whose optimal vectors are confirmed by the
independent exhaustive oracle.
"""

import os
import random
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TESTS = os.path.dirname(os.path.abspath(__file__))
for _p in (_TESTS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from freqcompiler import allocate_frequencies  # noqa: E402
from freqcompiler.core import (  # noqa: E402
    _cmp_marginal,
    _cmp_marginal_exact,
)
from oracle import brute_force_lex_min, objective_product  # noqa: E402


class TestExactMarginalComparison(unittest.TestCase):
    def test_close_pair_decided_by_integer_products(self):
        # Relative log-gain gap ~2.8e-5: the two marginal gains are close,
        # but the exact integer cross products order them unambiguously.
        c1, f1, c2, f2 = 11, 38, 9, 31
        self.assertEqual(_cmp_marginal_exact(c1, f1, c2, f2), -1)
        # Exact integer form of the comparison:
        #   (f1+1)**c1 * f2**c2  <  (f2+1)**c2 * f1**c1
        self.assertLess(
            pow(f1 + 1, c1) * pow(f2, c2),
            pow(f2 + 1, c2) * pow(f1, c1),
        )
        # Swapping the sides flips the verdict.
        self.assertEqual(_cmp_marginal_exact(c2, f2, c1, f1), 1)
        self.assertGreater(
            pow(f2 + 1, c2) * pow(f1, c1),
            pow(f1 + 1, c1) * pow(f2, c2),
        )

    def test_another_close_pair(self):
        c1, f1, c2, f2 = 7, 38, 5, 27
        self.assertEqual(_cmp_marginal_exact(c1, f1, c2, f2), -1)
        self.assertLess(
            pow(f1 + 1, c1) * pow(f2, c2),
            pow(f2 + 1, c2) * pow(f1, c1),
        )

    def test_equal_symmetry_ties(self):
        # Identical (count, frequency) heads are exactly equal.
        self.assertEqual(_cmp_marginal_exact(3, 4, 3, 4), 0)
        # Zero-count tokens have zero marginal gain.
        self.assertEqual(_cmp_marginal_exact(0, 0, 0, 5), 0)
        self.assertEqual(_cmp_marginal_exact(0, 3, 2, 1), -1)
        self.assertEqual(_cmp_marginal_exact(2, 1, 0, 3), 1)

    def test_float_screen_agrees_with_exact_on_random_states(self):
        rng = random.Random(99)
        for _ in range(20000):
            c1 = rng.randint(0, 100)
            f1 = rng.randint(1, 5000)
            c2 = rng.randint(0, 100)
            f2 = rng.randint(1, 5000)
            self.assertEqual(
                _cmp_marginal(c1, f1, c2, f2),
                _cmp_marginal_exact(c1, f1, c2, f2),
                msg=(c1, f1, c2, f2),
            )


class TestCuratedCloseSchemes(unittest.TestCase):
    """Small budgets + integer counts; expected vectors are the exhaustive
    lexicographic optimum (and are asserted against the oracle in-suite)."""

    CURATED = [
        # counts, budget N, lex-min optimal vector, note
        ((1, 1), 3, (1, 2), "exact product tie -> lex min"),
        ((1, 1, 1), 5, (1, 2, 2), "symmetric tie broken to latest"),
        ((1, 1, 1), 7, (2, 2, 3), "balanced + remainder at latest"),
        ((4, 3, 2), 12, (5, 4, 3), "runner-up product 331776 vs 360000"),
        ((5, 3, 2), 12, (6, 4, 2), "close products 1990656 vs 1889568"),
        ((7, 3, 2), 14, (8, 4, 2), "close products 536870912 vs 516560652"),
        ((3, 3, 2, 2), 12, (4, 4, 2, 2), "tie among second-best vectors"),
        ((1, 2, 3), 10, (2, 3, 5), "proportional-ish exact integer optimum"),
        ((5, 1, 1), 7, (5, 1, 1), "rare tokens keep mandatory cell only"),
    ]

    def test_curated_vectors(self):
        for counts, total, expected, note in self.CURATED:
            with self.subTest(case=note, counts=counts, total=total):
                got = allocate_frequencies(counts, len(counts), total)
                self.assertEqual(got, expected)
                oracle_vec = brute_force_lex_min(counts, total)
                self.assertEqual(got, oracle_vec)
                # The chosen vector attains the exhaustive best product.
                self.assertEqual(
                    objective_product(got, counts),
                    objective_product(oracle_vec, counts),
                )

    def test_chosen_scheme_strictly_beats_near_alternative(self):
        # (7,3,2) N=14: exact optimum (8,4,2) beats the close alternative
        # (9,3,2); the integer products differ, so no rounding ambiguity.
        counts = (7, 3, 2)
        win = objective_product((8, 4, 2), counts)
        near = objective_product((9, 3, 2), counts)
        self.assertEqual(win, 536870912)
        self.assertEqual(near, 516560652)
        self.assertGreater(win, near)
        self.assertEqual(
            allocate_frequencies(counts, 3, 14), (8, 4, 2)
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
