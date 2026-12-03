"""Tests for the prime field and the exact small-field share enumeration."""

import os
import random
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rss_crosscount.field import PrimeField, is_prime
from rss_crosscount.sharing import (
    check_distribution_independent,
    enumerate_input_views,
    node_pair_distribution,
    reconstruct_shares,
    split_secret,
)


class TestPrimeField(unittest.TestCase):
    def test_prime_predicate(self):
        for p in (2, 3, 5, 7, 11, 13, 17, 101):
            self.assertTrue(is_prime(p), p)
        for p in (0, 1, 4, 6, 8, 9, 10, 12, 15, 100):
            self.assertFalse(is_prime(p), p)

    def test_constructor_rejects_non_prime(self):
        with self.assertRaises(ValueError):
            PrimeField(4)
        with self.assertRaises(ValueError):
            PrimeField(1)
        with self.assertRaises(ValueError):
            PrimeField(0)

    def test_arithmetic_and_reduction(self):
        f = PrimeField(7)
        self.assertEqual(f.add(5, 6), 4)
        self.assertEqual(f.sub(0, 1), 6)
        self.assertEqual(f.mul(3, 5), 1)
        self.assertEqual(f.neg(1), 6)
        self.assertEqual(f.reduce(100), 2)
        self.assertEqual(f.reduce(-1), 6)

    def test_rand_in_range(self):
        f = PrimeField(5)
        rng = random.Random(0)
        for _ in range(500):
            v = f.rand(rng)
            self.assertIn(v, range(5))


class TestSharing(unittest.TestCase):
    def test_split_reconstructs_for_every_value(self):
        for p in (2, 3, 5, 7, 13):
            f = PrimeField(p)
            rng = random.Random(100 + p)
            for x in range(p):
                triple = split_secret(f, x, rng)
                self.assertEqual(
                    reconstruct_shares(triple.as_tuple(), p), x % p
                )
                # Each node's pair is exactly the adjacent ring pair.
                self.assertEqual(triple.node_pair(0), (triple.s0, triple.s1))
                self.assertEqual(triple.node_pair(1), (triple.s1, triple.s2))
                self.assertEqual(triple.node_pair(2), (triple.s2, triple.s0))

    def test_enumeration_count(self):
        for p in (2, 3, 5, 7):
            views = enumerate_input_views(p, secret=0)
            self.assertEqual(len(views), p * p)
            for t in views:
                self.assertEqual(sum(t.as_tuple()) % p, 0)

    def test_node_pair_distribution_uniform_and_value_independent(self):
        # The headline requirement: small-field enumeration proves the raw
        # input-share pair held by any single node has a distribution that
        # does not depend on the input value.
        for p in (2, 3, 5, 7):
            dist = node_pair_distribution(p)
            self.assertEqual(set(dist.keys()), {0, 1, 2})
            for node in range(3):
                self.assertEqual(set(dist[node].keys()), set(range(p)))
                reference: Counter = dist[node][0]
                self.assertEqual(len(reference), p * p)
                for x in range(p):
                    counter = dist[node][x]
                    # Every adjacent pair occurs exactly once among the p^2
                    # splits of a fixed secret.
                    self.assertEqual(len(counter), p * p)
                    self.assertTrue(all(count == 1 for count in counter.values()))
                    # And the full pair->frequency map is identical for every x.
                    self.assertEqual(dict(counter), dict(reference))

    def test_check_distribution_report_ok(self):
        for p in (2, 3, 5, 7, 11):
            report = check_distribution_independent(p)
            self.assertTrue(report["ok"], report)
            self.assertTrue(report["uniform"])
            self.assertTrue(report["independent_of_value"])
            self.assertEqual(report["triples_enumerated"], p**3)
            self.assertEqual(report["splits_per_value"], p**2)
            self.assertEqual(report["pairs_per_node"], {0: p**2, 1: p**2, 2: p**2})

    def test_empirical_split_pair_is_uniform_with_fixed_seed(self):
        # Deterministic empirical cross-check alongside the exact enumeration:
        # over many random splits of a fixed secret, every pair is observed.
        p = 7
        f = PrimeField(p)
        rng = random.Random(20261204)
        observed = {node: Counter() for node in range(3)}
        trials = 4900
        for _ in range(trials):
            t = split_secret(f, 3, rng)  # fixed input value x=3
            for node in range(3):
                observed[node][t.node_pair(node)] += 1
        for node in range(3):
            self.assertEqual(len(observed[node]), p * p)
            for pair, count in observed[node].items():
                # Expected ~100 per pair; generous deterministic bounds.
                self.assertGreater(count, 40, (node, pair, count))
                self.assertLess(count, 180, (node, pair, count))


if __name__ == "__main__":
    unittest.main(verbosity=2)
