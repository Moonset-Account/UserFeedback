"""Exact integer allocation: optimality, lexicographic tie-break, and the
budget feasibility boundary.  Every small case is checked against the
independent exhaustive oracle in ``oracle.py``."""

import os
import random
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TESTS = os.path.dirname(os.path.abspath(__file__))
for _p in (_TESTS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from freqcompiler import (  # noqa: E402
    UnrepresentableError,
    allocate_frequencies,
    optimize_allocation,
)
from oracle import brute_force_lex_min, random_case  # noqa: E402


class TestLexicographicTieBreak(unittest.TestCase):
    def test_symmetric_counts_share_extra_to_latest_token(self):
        # Three equally observed tokens, budgets 5/6/7.  All optimal vectors
        # maximise the product of frequencies; the lex-min vector keeps the
        # earliest coordinates as small as possible.
        self.assertEqual(allocate_frequencies((1, 1, 1), 3, 5), (1, 2, 2))
        self.assertEqual(allocate_frequencies((1, 1, 1), 3, 6), (2, 2, 2))
        self.assertEqual(allocate_frequencies((1, 1, 1), 3, 7), (2, 2, 3))
        self.assertEqual(allocate_frequencies((2, 2, 2), 3, 7), (2, 2, 3))

    def test_two_way_tie_picks_lex_min(self):
        # N == k: every appeared token gets exactly one cell (no freedom).
        self.assertEqual(allocate_frequencies((1, 1), 2, 2), (1, 1))
        # One extra unit on two equal-count tokens: (1,2) and (2,1) tie in
        # product; lex-min is (1,2) -> the LATER token receives the extra cell.
        self.assertEqual(allocate_frequencies((1, 1), 2, 3), (1, 2))
        self.assertEqual(allocate_frequencies((3, 3), 2, 3), (1, 2))

    def test_all_zero_counts_pushes_budget_to_last_enabled(self):
        # No observations: every feasible vector is equally optimal; the
        # lexicographically smallest vector places all mass on the last
        # enabled position.
        self.assertEqual(allocate_frequencies((0, 0, 0), 3, 4), (0, 0, 4))
        # With index 1 disabled, the last enabled position is index 2.
        self.assertEqual(
            allocate_frequencies((0, 0, 0), 3, 4, disabled_indices=frozenset({1})),
            (0, 0, 4),
        )
        # Only the first position enabled.
        self.assertEqual(
            allocate_frequencies((0, 0, 0), 3, 4, disabled_indices=frozenset({1, 2})),
            (4, 0, 0),
        )


class TestExhaustiveOracleEquivalence(unittest.TestCase):
    def test_full_small_grid(self):
        checked = 0
        for v_size in range(1, 5):
            for total in range(1, 7):
                for counts in _count_grid(v_size, 0, 2):
                    for disabled in (frozenset(), frozenset({0})):
                        conflict = any(
                            counts[i] > 0 and i in disabled for i in range(v_size)
                        )
                        appeared = sum(
                            1
                            for i, c in enumerate(counts)
                            if c > 0 and i not in disabled
                        )
                        infeasible = conflict or appeared > total or (
                            len(disabled) == v_size
                        )
                        if infeasible:
                            with self.assertRaises(UnrepresentableError):
                                allocate_frequencies(
                                    counts, v_size, total, disabled_indices=disabled
                                )
                            continue
                        got = allocate_frequencies(
                            counts, v_size, total, disabled_indices=disabled
                        )
                        want = brute_force_lex_min(counts, total, disabled)
                        self.assertEqual(got, want, msg=(counts, total, disabled))
                        self._assert_invariants(got, counts, total, disabled)
                        checked += 1
        self.assertGreater(checked, 700)

    def test_seeded_random_cases(self):
        rng = random.Random(20261204)
        checked = 0
        for _ in range(400):
            counts, total, disabled = random_case(rng)
            try:
                want = brute_force_lex_min(counts, total, disabled)
            except ValueError:
                with self.assertRaises(UnrepresentableError):
                    allocate_frequencies(
                        counts, len(counts), total, disabled_indices=disabled
                    )
                continue
            got = allocate_frequencies(
                counts, len(counts), total, disabled_indices=disabled
            )
            self.assertEqual(got, want, msg=(counts, total, disabled))
            self._assert_invariants(got, counts, total, disabled)
            checked += 1
        self.assertGreater(checked, 150)

    def test_allocation_objective_is_exact_product(self):
        allocation = optimize_allocation((1, 2, 3), 3, 10)
        self.assertEqual(allocation.frequencies, (2, 3, 5))
        self.assertEqual(allocation.objective_product, 2**1 * 3**2 * 5**3)


    @staticmethod
    def _assert_invariants(freq, counts, total, disabled):
        assert sum(freq) == total
        for i, f in enumerate(freq):
            assert f >= 0
            if i in disabled:
                assert f == 0
            if counts[i] > 0 and i not in disabled:
                assert f >= 1


def _count_grid(v_size, lo, hi):
    import itertools

    for combo in itertools.product(range(lo, hi + 1), repeat=v_size):
        yield combo


if __name__ == "__main__":
    unittest.main(verbosity=2)
