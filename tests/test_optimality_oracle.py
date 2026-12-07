"""Exact-optimality cross-checks and seeded synthetic fuzzing.

The generator's exhaustive cap-scan solver is compared against the separate
brute-force oracle in ``tests/oracle.py`` on hand-built instances and on
many seeded tiny random instances.  A second, slightly larger random suite
checks every structural invariant of whatever the generator returns.

All data is local synthetic; no network or real accounts are involved.
"""

from __future__ import annotations

import os
import random
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for path in (ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import codebook  # noqa: E402
from oracle import brute_optimum  # noqa: E402
from test_codebook import (  # noqa: E402
    BRIDGE,
    BUDGET_INTERACTION,
    CHAIN_OBSTRUCTION,
    CYCLIC_INTERLEAVING,
    K_ALL_MISMATCHED,
    K_ALL_PROPORTIONAL,
    M1_GROUPS,
    SCALAR_TRADEOFF,
    AXIS_SPLIT,
    assert_encoding_valid,
)


class TestAgainstBruteForceOracle(unittest.TestCase):
    """Every hand case must agree with the independent exhaustive oracle."""

    CASES = [
        # (name, word_vectors, N, M, K)
        ("bridge-8", BRIDGE, 8, 2, 2),
        ("bridge-7-infeasible", BRIDGE, 7, 2, 2),
        ("scalar-N6", SCALAR_TRADEOFF, 6, 2, 2),
        ("scalar-N5", SCALAR_TRADEOFF, 5, 2, 2),
        ("axis-K1-N4", AXIS_SPLIT, 4, 2, 1),
        ("axis-K1-N2", AXIS_SPLIT, 2, 2, 1),
        ("m1-groups", M1_GROUPS, 4, 1, 2),
        ("k-all-proportional", K_ALL_PROPORTIONAL, 3, 2, 2),
        ("k-all-mismatched", K_ALL_MISMATCHED, 4, 2, 2),
        ("cycle-8", CYCLIC_INTERLEAVING, 8, 2, 2),
        ("cycle-7-infeasible", CYCLIC_INTERLEAVING, 7, 2, 2),
        ("chain-obstruction", CHAIN_OBSTRUCTION, 9, 3, 2),
        ("budget-interaction", BUDGET_INTERACTION, 4, 3, 1),
        ("single-cat-m1", {"x": (5,), "y": (3,)}, 2, 1, 1),
        ("all-zero", {"z": (0, 0), "q": (0, 0)}, 5, 2, 3),
    ]

    def test_hand_cases_match_oracle(self):
        for name, wv, n_limit, m_limit, k in self.CASES:
            with self.subTest(case=name):
                result = codebook.generate_codebook(wv, n_limit, m_limit, k)
                oracle_best, oracle_status = brute_optimum(
                    wv, n_limit, m_limit, k, node_budget=1_000_000
                )
                self.assertEqual(
                    oracle_status, "ok",
                    msg=f"oracle budget exhausted for {name}",
                )
                if oracle_best is None:
                    self.assertEqual(
                        result.status, "infeasible",
                        msg=f"{name}: generator {result.status} but oracle says infeasible",
                    )
                else:
                    self.assertEqual(
                        result.status, "optimal",
                        msg=f"{name}: generator {result.status} but oracle optimum {oracle_best}",
                    )
                    self.assertEqual(
                        result.bottleneck,
                        oracle_best,
                        msg=f"{name}: generator B={result.bottleneck} vs oracle {oracle_best}",
                    )
                    assert_encoding_valid(self, result, wv)


class TestRandomTinyOptimality(unittest.TestCase):
    SEED = 20261208
    TRIALS = 80

    def test_seeded_random_instances_agree_with_oracle(self):
        rng = random.Random(self.SEED)
        compared = 0
        skipped = 0
        for trial in range(self.TRIALS):
            n_words = rng.randint(1, 3)
            width = rng.choice([1, 2, 2])
            wv = {
                f"w{i}": tuple(rng.randint(0, 2) for _ in range(width))
                for i in range(n_words)
            }
            n_active = sum(1 for row in wv.values() if sum(row) > 0)
            m_limit = rng.randint(1, 3)
            k = rng.randint(1, max(1, min(3, n_active)))
            n_limit = rng.randint(
                max(1, n_active), max(1, n_active * m_limit + 2)
            )

            result = codebook.generate_codebook(wv, n_limit, m_limit, k)
            oracle_best, oracle_status = brute_optimum(
                wv, n_limit, m_limit, k, node_budget=200_000
            )
            if oracle_status == "budget":
                skipped += 1
                continue

            if oracle_best is None:
                self.assertEqual(
                    result.status, "infeasible",
                    msg=(
                        f"trial {trial}: wv={wv} N={n_limit} M={m_limit} K={k} "
                        f"generator={result.status} oracle=infeasible"
                    ),
                )
            else:
                self.assertEqual(
                    result.status, "optimal",
                    msg=(
                        f"trial {trial}: wv={wv} N={n_limit} M={m_limit} K={k} "
                        f"generator={result.status} message={result.message}"
                    ),
                )
                self.assertEqual(
                    result.bottleneck,
                    oracle_best,
                    msg=(
                        f"trial {trial}: wv={wv} N={n_limit} M={m_limit} K={k} "
                        f"generator B={result.bottleneck} oracle B={oracle_best}"
                    ),
                )
                assert_encoding_valid(self, result, wv)
            compared += 1

        # The bounded random set must actually exercise the oracle path.
        self.assertGreaterEqual(compared, 40, f"only {compared} oracle comparisons ran")


class TestRandomInvariants(unittest.TestCase):
    SEED = 48831
    TRIALS = 150

    def test_seeded_medium_synthetic_instances_satisfy_all_rules(self):
        rng = random.Random(self.SEED)
        optimal_count = 0
        infeasible_count = 0
        for trial in range(self.TRIALS):
            n_words = rng.randint(1, 6)
            width = rng.randint(1, 3)
            wv = {
                f"word-{i}": tuple(rng.randint(0, 3) for _ in range(width))
                for i in range(n_words)
            }
            n_active = sum(1 for row in wv.values() if sum(row) > 0)
            m_limit = rng.randint(1, 3)
            k = rng.randint(1, max(1, min(2, n_active)))
            n_limit = rng.randint(
                max(1, n_active), n_active * m_limit + 3
            )

            result = codebook.generate_codebook(wv, n_limit, m_limit, k)
            self.assertIn(result.status, ("optimal", "infeasible"))

            if result.status == "infeasible":
                infeasible_count += 1
                continue

            optimal_count += 1
            report = result.verify()
            self.assertTrue(
                report.ok,
                msg=(
                    f"trial {trial}: wv={wv} N={n_limit} M={m_limit} K={k} "
                    f"errors={report.errors}"
                ),
            )
            for word, original in wv.items():
                self.assertEqual(result.decode(word), tuple(original))
            self.assertLessEqual(result.used_codewords, n_limit)
            for ids in result.reverse_query_table.values():
                self.assertLessEqual(len(ids), m_limit)
            for vector, supporters in result.vector_support.items():
                self.assertGreaterEqual(len(supporters), k)

        # Both outcomes must occur across the synthetic sweep so the tests
        # exercise feasible and infeasible branches.
        self.assertGreater(optimal_count, 0)
        self.assertGreater(infeasible_count, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
