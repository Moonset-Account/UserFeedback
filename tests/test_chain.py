"""Exact tests for the adjacent-ratio-chain envelope propagation."""

import math
import random
import unittest

from seal_ruler import chain_ratio_envelopes
from seal_ruler.solver import ChainEnvelope


def _assert_chain_cap(self, r, cap, mode):
    for i in range(len(r) - 1):
        if mode == "absolute":
            self.assertLessEqual(abs(r[i + 1] - r[i]), cap + 1e-9)
        else:
            q = 1.0 + cap
            self.assertLessEqual(r[i + 1] / r[i], q + 1e-9)
            self.assertLessEqual(r[i] / r[i + 1], q + 1e-9)


class TestChainEnvelopeBasics(unittest.TestCase):
    def test_single_cell_returns_box_unchanged(self):
        env = chain_ratio_envelopes([1.5], [2.5], 0.01, "absolute")
        self.assertTrue(env.feasible)
        self.assertEqual(env.ratio_low, [1.5])
        self.assertEqual(env.ratio_high, [2.5])
        # Cap has no adjacent edge on a one-cell chain.
        env_none = chain_ratio_envelopes([1.5], [2.5], None)
        self.assertEqual(env_none.ratio_low, [1.5])

    def test_no_cap_returns_raw_boxes(self):
        u = [0.5, 1.0, 2.0]
        v = [1.5, 3.0, 4.0]
        env = chain_ratio_envelopes(u, v, None)
        self.assertIsInstance(env, ChainEnvelope)
        self.assertEqual(env.ratio_low, u)
        self.assertEqual(env.ratio_high, v)
        self.assertTrue(env.feasible)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            chain_ratio_envelopes([1.0], [0.5], None)  # low > high
        with self.assertRaises(ValueError):
            chain_ratio_envelopes([1.0], [2.0], -0.1)
        with self.assertRaises(ValueError):
            chain_ratio_envelopes([1.0], [2.0], 1.0, change_mode="bogus")
        with self.assertRaises(ValueError):
            chain_ratio_envelopes([0.0], [2.0], 0.1, change_mode="relative")


class TestAbsolutePropagation(unittest.TestCase):
    def test_hand_case_cap_tightens_minimum(self):
        # Two equal-width cells; raw boxes r0 in [0.5,10], r1 in [9,11],
        # cap kappa=1.  The low closure forces r0 >= r1 - 1 >= 8.
        env = chain_ratio_envelopes([0.5, 9.0], [10.0, 11.0], 1.0, "absolute")
        self.assertTrue(env.feasible, env.infeasible_reason)
        self.assertAlmostEqual(env.ratio_low[0], 8.0, places=12)
        self.assertAlmostEqual(env.ratio_low[1], 9.0, places=12)
        self.assertAlmostEqual(env.ratio_high[0], 10.0, places=12)
        self.assertAlmostEqual(env.ratio_high[1], 11.0, places=12)
        _assert_chain_cap(self, env.ratio_low, 1.0, "absolute")
        _assert_chain_cap(self, env.ratio_high, 1.0, "absolute")

    def test_cap_zero_forces_common_ratio_intersection(self):
        # Boxes overlap at a common ratio in [2, 3].
        env = chain_ratio_envelopes([1.0, 2.0], [2.0, 4.0], 0.0, "absolute")
        self.assertTrue(env.feasible)
        self.assertAlmostEqual(env.ratio_low[0], 2.0)
        self.assertAlmostEqual(env.ratio_low[1], 2.0)
        self.assertAlmostEqual(env.ratio_high[0], 2.0)  # min of highs = 2
        self.assertAlmostEqual(env.ratio_high[1], 2.0)

    def test_cap_zero_disjoint_boxes_infeasible(self):
        env = chain_ratio_envelopes([1.0, 9.0], [2.0, 11.0], 0.0, "absolute")
        self.assertFalse(env.feasible)
        self.assertIsNotNone(env.infeasible_reason)

    def test_tight_cap_between_wide_jump_is_infeasible(self):
        # r0 <= 2 while r1 >= 10; cap 3 cannot bridge a gap of 8.
        env = chain_ratio_envelopes([1.0, 10.0], [2.0, 12.0], 3.0, "absolute")
        self.assertFalse(env.feasible)

    def test_propagation_is_global_across_long_chain(self):
        # A single tight box at the far end propagates both directions.
        n = 5
        u = [0.0] * n
        v = [100.0] * n
        u[4] = 9.0
        v[4] = 11.0
        cap = 1.0
        env = chain_ratio_envelopes(u, v, cap, "absolute")
        self.assertTrue(env.feasible)
        # Low envelope m_i = max_j u_j - cap*|i-j| -> cone from cell 4.
        expected_low = [9 - 4, 9 - 3, 9 - 2, 9 - 1, 9]
        for got, exp in zip(env.ratio_low, expected_low):
            self.assertAlmostEqual(got, exp, places=10)
        # High envelope is the min of the local v=100 and the tight upper
        # cone v_4 + cap*|i-4| = 11 + |i-4| -> [15,14,13,12,11].
        expected_high = [15, 14, 13, 12, 11]
        for got, exp in zip(env.ratio_high, expected_high):
            self.assertAlmostEqual(got, exp, places=10)
        _assert_chain_cap(self, env.ratio_low, cap, "absolute")
        _assert_chain_cap(self, env.ratio_high, cap, "absolute")


class TestRelativePropagation(unittest.TestCase):
    def test_uniform_boxes_unchanged(self):
        env = chain_ratio_envelopes([1.0, 1.0, 1.0], [2.0, 2.0, 2.0], 0.1, "relative")
        self.assertTrue(env.feasible)
        self.assertEqual(env.ratio_low, [1.0, 1.0, 1.0])
        self.assertEqual(env.ratio_high, [2.0, 2.0, 2.0])
        _assert_chain_cap(self, env.ratio_low, 0.1, "relative")

    def test_multiplicative_propagation(self):
        # Feasible but cap-tightened chain: r0 box [1,2], r1 box [1.9,2.1],
        # eta=0.5 (q=1.5).  The low closure forces m0 >= u1/q = 1.9/1.5.
        env = chain_ratio_envelopes([1.0, 1.9], [2.0, 2.1], 0.5, "relative")
        self.assertTrue(env.feasible, env.infeasible_reason)
        self.assertAlmostEqual(env.ratio_low[0], 1.9 / 1.5, places=9)
        self.assertAlmostEqual(env.ratio_low[1], 1.9, places=9)
        self.assertAlmostEqual(env.ratio_high[0], 2.0, places=9)
        self.assertAlmostEqual(env.ratio_high[1], 2.1, places=9)
        _assert_chain_cap(self, env.ratio_low, 0.5, "relative")
        _assert_chain_cap(self, env.ratio_high, 0.5, "relative")

    def test_relative_tight_cap_infeasible(self):
        env = chain_ratio_envelopes([1.0, 100.0], [1.0, 100.0], 0.01, "relative")
        self.assertFalse(env.feasible)


class TestEnvelopeInvariantsRandom(unittest.TestCase):
    def test_random_envelopes_are_ordered_and_capped(self):
        rng = random.Random(424242)
        for _ in range(300):
            n = rng.randint(1, 9)
            u = [rng.uniform(0.1, 10.0) for _ in range(n)]
            v = [u[i] + rng.uniform(0.0, 3.0) for i in range(n)]
            mode = rng.choice(["absolute", "relative"])
            cap = rng.choice(
                [0.0, rng.uniform(0.0, 2.0)]
                if mode == "absolute"
                else [0.0, rng.uniform(0.0, 0.5)]
            )
            env = chain_ratio_envelopes(u, v, cap, mode)
            self.assertEqual(len(env.ratio_low), n)
            self.assertEqual(len(env.ratio_high), n)
            if env.feasible:
                for i in range(n):
                    self.assertLessEqual(env.ratio_low[i], env.ratio_high[i] + 1e-8)
                    self.assertGreaterEqual(env.ratio_low[i], u[i] - 1e-8)
                    self.assertLessEqual(env.ratio_high[i], v[i] + 1e-8)
                _assert_chain_cap(self, env.ratio_low, cap, mode)
                _assert_chain_cap(self, env.ratio_high, cap, mode)
            else:
                self.assertIsNotNone(env.infeasible_reason)


if __name__ == "__main__":
    unittest.main()
