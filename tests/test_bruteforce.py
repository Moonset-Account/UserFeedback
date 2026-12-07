"""Independent brute-force oracle for the exact integer-share solver.

The oracle re-derives the problem from scratch with a different enumeration
strategy (``itertools.product`` over every group's share splits) and scans
*all* global plans. It is deliberately small-scale so the exhaustive scan is
cheap; it is used to prove the DP solver returns the true optimum, not merely
a feasible plan.
"""

import itertools
import os
import random
import sys
import unittest
from fractions import Fraction

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from envelope_plan import solve_integer  # noqa: E402


def frac(value):
    if isinstance(value, Fraction):
        return value
    return Fraction(str(value))


def all_share_vectors(length, fit_indices, j_count, denominator):
    """All full-J integer share vectors summing to D with zeros outside fit."""
    width = len(fit_indices)
    vectors = []
    for composition in itertools.product(range(denominator + 1), repeat=width):
        if sum(composition) != denominator:
            continue
        full = [0] * j_count
        for index, shares in zip(fit_indices, composition):
            full[index] = shares
        vectors.append(tuple(full))
    return vectors


def brute_force_optimum(distributions, envelopes, denominator):
    """Exhaustively enumerate every global share plan; return best cost."""
    caps = [int(c) for c, _ in envelopes]
    prices = [frac(p) for _, p in envelopes]
    j_count = len(caps)

    # Build per-class groups: (cid, length, weight, profile list).
    class_groups = []
    for cid, distribution in distributions.items():
        entries = []
        total = sum((frac(w) for w in distribution.values() if frac(w) > 0),
                    Fraction(0))
        for length, weight in distribution.items():
            length = int(length)
            w = frac(weight)
            if w == 0:
                continue
            w = w / total
            fit = tuple(j for j, cap in enumerate(caps) if cap >= length)
            if not fit:
                return None  # infeasible by fitting
            profiles = all_share_vectors(length, fit, j_count, denominator)
            entries.append((length, w, profiles))
        class_groups.append((cid, entries))

    # Flatten every decision group across all classes.
    flat_groups = []
    for cid, entries in class_groups:
        for length, w, profiles in entries:
            flat_groups.append((cid, length, w, profiles))

    best_cost = None
    best_count = 0
    for choice in itertools.product(*[g[3] for g in flat_groups]):
        # q[cid][j] = sum_l w * n[j] / D
        q = {cid: [Fraction(0) for _ in range(j_count)] for cid, _ in class_groups}
        for (cid, length, w, _profiles), n_tuple in zip(flat_groups, choice):
            for j, shares in enumerate(n_tuple):
                q[cid][j] += w * Fraction(shares, denominator)
        reference = q[class_groups[0][0]]
        if any(q[cid] != reference for cid, _ in class_groups[1:]):
            continue
        best_count += 1
        cost = sum((reference[j] * prices[j] for j in range(j_count)), Fraction(0))
        if best_cost is None or cost < best_cost:
            best_cost = cost

    return best_cost, best_count


class TestBruteForceOracleFixed(unittest.TestCase):
    def test_canonical_instance(self):
        distributions = {
            "A": {1: 1},
            "B": {1: Fraction(1, 2), 3: Fraction(1, 2)},
        }
        envelopes = [(2, 1), (4, 5)]
        oracle_cost, scanned = brute_force_optimum(
            distributions, envelopes, denominator=2
        )
        self.assertEqual(oracle_cost, Fraction(3))
        self.assertGreater(scanned, 0)
        plan = solve_integer(distributions, envelopes, denominator=2)
        self.assertEqual(plan.expected_postage, oracle_cost)
        self.assertTrue(plan.check().ok)

    def test_interleaved_instance(self):
        distributions = {
            "L": {1: Fraction(1, 2), 2: Fraction(1, 2)},
            "M": {2: Fraction(1, 2), 3: Fraction(1, 2)},
            "H": {3: Fraction(1, 2), 4: Fraction(1, 2)},
        }
        envelopes = [(2, 1), (3, 2), (5, 10)]
        oracle_cost, scanned = brute_force_optimum(
            distributions, envelopes, denominator=2
        )
        self.assertEqual(oracle_cost, Fraction(6))
        plan = solve_integer(distributions, envelopes, denominator=2)
        self.assertEqual(plan.expected_postage, oracle_cost)
        self.assertTrue(plan.check().ok)

    def test_deterministic_one_share_mode(self):
        distributions = {
            "A": {1: Fraction(1, 3), 2: Fraction(2, 3)},
            "B": {2: Fraction(1, 2), 3: Fraction(1, 2)},
        }
        envelopes = [(2, 4), (3, 1), (5, 6)]
        oracle_cost, _ = brute_force_optimum(
            distributions, envelopes, denominator=1
        )
        plan = solve_integer(distributions, envelopes, denominator=1)
        self.assertEqual(plan.expected_postage, oracle_cost)
        self.assertTrue(plan.check().ok)


class TestBruteForceOracleRandom(unittest.TestCase):
    def test_many_synthetic_instances_match_exhaustive_optimum(self):
        rng = random.Random(20261208)
        lengths_pool = [1, 2]
        capacity_choices = [2, 3]
        price_choices = [1, 2, 4, 7]

        for case in range(48):
            n_classes = rng.randint(1, 2)
            envelopes = []
            for cap in sorted(rng.sample(capacity_choices, rng.randint(1, 2))):
                envelopes.append((cap, rng.choice(price_choices)))
            # Ensure at least one envelope fits every possible length.
            max_cap = max(cap for cap, _ in envelopes)
            lengths = [l for l in lengths_pool if l <= max_cap]
            if not lengths:
                envelopes.append((2, rng.choice(price_choices)))
                lengths = lengths_pool
            d = rng.choice([1, 2])

            distributions = {}
            for c in range(n_classes):
                cid = f"C{c}"
                chosen_lengths = rng.sample(lengths, rng.randint(1, len(lengths)))
                distributions[cid] = {
                    length: rng.randint(1, 3) for length in chosen_lengths
                }

            oracle = brute_force_optimum(distributions, envelopes, d)
            self.assertIsNotNone(oracle, msg=f"case {case}: oracle found no plan")
            oracle_cost, scanned = oracle
            plan = solve_integer(distributions, envelopes, denominator=d)
            report = plan.check()
            self.assertTrue(
                report.ok,
                msg=f"case {case}: plan invalid: {report.errors}",
            )
            self.assertEqual(
                plan.expected_postage,
                oracle_cost,
                msg=(
                    f"case {case}: DP cost {plan.expected_postage} != "
                    f"brute force {oracle_cost} "
                    f"dist={distributions} envs={envelopes} D={d} "
                    f"scanned={scanned}"
                ),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
