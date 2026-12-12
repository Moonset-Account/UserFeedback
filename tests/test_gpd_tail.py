"""Tests for :mod:`gpd_tail`.

The oracle is an independent 80-digit evaluation of the inverse survival
function, and the shipped ``S13`` fixture supplies the task's own
high-precision reference values.  Run with ``python3 -m unittest`` or via
the project's ``verify.py`` entry point.
"""

from __future__ import annotations

import math
import sys
import time
import unittest
from fractions import Fraction
from pathlib import Path

import mpmath as mp
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import S13  # noqa: E402  (shipped reference material, kept intact)
from gpd_tail import tail_threshold  # noqa: E402

REL_TOL = 2e-11
DPS = 80


def oracle(shape, scale, log_survival):
    """Independent high-precision inverse survival value as a float."""
    with mp.workdps(DPS):
        k = mp.mpf(float(shape))
        sigma = mp.mpf(float(scale))
        lp = mp.mpf(float(log_survival))
        if k == 0:
            value = -sigma * lp
        else:
            value = sigma * mp.expm1(-k * lp) / k
        try:
            return float(value)
        except OverflowError:
            return math.inf if value > 0 else -math.inf


def rel_error(got, want):
    if want == 0.0:
        return 0.0 if got == 0.0 else math.inf
    if math.isinf(want):
        return 0.0 if got == want else math.inf
    if math.isnan(got):
        return math.inf
    return abs(got - want) / abs(want)


class ReferenceFixtureTests(unittest.TestCase):
    def test_all_fixture_tiers(self):
        for seed in (17, 3, 2024):
            for tier in (0, 1, 2):
                data, reference = S13.fixture(np.random.default_rng(seed), tier)
                want = np.asarray(reference(), dtype=np.float64)
                got = np.asarray(
                    tail_threshold(data["shape"], data["scale"], data["logp"]),
                    dtype=np.float64,
                )
                self.assertEqual(got.shape, want.shape)
                err = np.array([rel_error(g, w) for g, w in zip(got, want)])
                self.assertLessEqual(
                    float(err.max()),
                    REL_TOL,
                    msg=f"seed={seed} tier={tier} max_rel_err={err.max():.3e}",
                )

    def test_negative_shape_inside_support_for_fixture(self):
        for seed in (17, 3, 2024):
            data, _ = S13.fixture(np.random.default_rng(seed), 1)
            got = np.asarray(
                tail_threshold(data["shape"], data["scale"], data["logp"]),
                dtype=np.float64,
            )
            for k, sigma, x in zip(data["shape"], data["scale"], got):
                if k < 0:
                    # exact-arithmetic support check
                    inside = 1 + Fraction(float(k)) * Fraction(float(x)) / Fraction(float(sigma))
                    self.assertGreater(inside, 0, msg=f"k={k} x={x} sigma={sigma}")


class OracleSweepTests(unittest.TestCase):
    def test_random_sweep(self):
        rng = np.random.default_rng(90210)
        n = 2000
        shape = rng.uniform(-0.35, 0.35, n)
        shape[::5] = rng.uniform(-1e-13, 1e-13, shape[::5].size)
        shape[::11] = 0.0
        shape[::17] = rng.uniform(-0.999, -0.5, shape[::17].size)
        scale = rng.uniform(0.05, 50.0, n)
        logp = -rng.uniform(0.0, 700.0, n)
        logp[::7] = -rng.uniform(0.0, 1e-9, logp[::7].size)
        logp[:20] = -700.0

        got = np.asarray(tail_threshold(shape, scale, logp), dtype=np.float64)
        worst = 0.0
        worst_args = None
        for k, s, p, g in zip(shape, scale, logp, got):
            e = rel_error(float(g), oracle(k, s, p))
            if e > worst:
                worst, worst_args = e, (float(k), float(s), float(p))
        self.assertLessEqual(worst, REL_TOL, msg=f"worst={worst:.3e} at {worst_args}")

    def test_zero_shape_is_exact_closed_form(self):
        scale = np.array([0.7, 1.0, 9.0, 3.3])
        logp = np.array([-0.2, -1e-12, -700.0, 0.0])
        got = np.asarray(tail_threshold(np.zeros(4), scale, logp))
        want = -scale * logp
        np.testing.assert_array_equal(got, want)

    def test_continuity_across_zero(self):
        scale = 2.5
        logp = -3.0
        small = 1e-14
        left = oracle(-small, scale, logp)
        right = oracle(small, scale, logp)
        got = tail_threshold(np.array([-small, 0.0, small]), scale, logp)
        self.assertLessEqual(rel_error(float(got[1]), left), 1e-9)
        self.assertLessEqual(rel_error(float(got[1]), right), 1e-9)
        self.assertLessEqual(abs(got[0] - got[2]) / got[2], 1e-9)

    def test_extreme_log_survival_negative_shape(self):
        # Saturation: x approaches the upper support bound -sigma/k.
        shape = np.array([-0.18, -0.5, -0.999, -1e-12])
        scale = np.array([9.0, 0.7, 4.0, 1.0])
        logp = np.full(4, -700.0)
        got = np.asarray(tail_threshold(shape, scale, logp))
        for k, s, x in zip(shape, scale, got):
            bound = -s / k
            self.assertLessEqual(abs(x - oracle(k, s, -700.0)) / abs(oracle(k, s, -700.0)), REL_TOL)
            self.assertLess(x, bound)
            self.assertGreater(1 + Fraction(float(k)) * Fraction(float(x)) / Fraction(float(s)), 0)

    def test_monotone_in_log_survival(self):
        shape = np.array([-0.1, 0.0, 0.1])
        scale = np.full(3, 2.0)
        logp = -np.array([0.0, 0.5, 1.0, 10.0, 100.0, 700.0])
        grid = np.asarray(tail_threshold(shape[:, None], scale[:, None], logp[None, :]))
        diffs = np.diff(grid, axis=1)
        self.assertTrue(np.all(diffs > 0))

    def test_overflow_matches_reference_infinity(self):
        got = tail_threshold(2.0, 9.0, -700.0)
        self.assertEqual(got, math.inf)


class InterfaceTests(unittest.TestCase):
    def test_scalar_returns_float(self):
        got = tail_threshold(0.1, 2.0, -3.0)
        self.assertIsInstance(got, float)
        self.assertLessEqual(rel_error(got, oracle(0.1, 2.0, -3.0)), REL_TOL)

    def test_list_inputs_and_broadcast(self):
        got = tail_threshold([0.0, 0.1], [1.0, 2.0], -1.0)
        self.assertEqual(got.shape, (2,))
        want = np.array([1.0, oracle(0.1, 2.0, -1.0)])
        np.testing.assert_allclose(got, want, rtol=REL_TOL, atol=0)

    def test_column_broadcast(self):
        shape = np.array([[-0.1], [0.0], [0.1]])
        scale = np.array([[1.0], [2.0], [3.0]])
        got = tail_threshold(shape, scale, np.full((1, 4), -2.0))
        self.assertEqual(got.shape, (3, 4))
        for i, k in enumerate(shape[:, 0]):
            for j in range(4):
                self.assertLessEqual(rel_error(float(got[i, j]), oracle(k, scale[i], -2.0)), REL_TOL)

    def test_nan_propagates(self):
        got = tail_threshold(np.nan, 1.0, -1.0)
        self.assertTrue(math.isnan(got))

    def test_does_not_mutate_inputs(self):
        shape = np.array([-0.2, 0.0, 0.2])
        scale = np.array([1.0, 2.0, 3.0])
        logp = np.array([-1.0, -2.0, -3.0])
        shape0, scale0, logp0 = shape.copy(), scale.copy(), logp.copy()
        tail_threshold(shape, scale, logp)
        np.testing.assert_array_equal(shape, shape0)
        np.testing.assert_array_equal(scale, scale0)
        np.testing.assert_array_equal(logp, logp0)


class PerformanceTests(unittest.TestCase):
    def test_at_least_25x_faster_than_reference(self):
        data, reference = S13.fixture(np.random.default_rng(17), 1)

        ref_times = []
        for _ in range(5):
            t0 = time.perf_counter_ns()
            reference()
            ref_times.append((time.perf_counter_ns() - t0) / 1e6)

        our_times = []
        for _ in range(50):
            t0 = time.perf_counter_ns()
            tail_threshold(data["shape"], data["scale"], data["logp"])
            our_times.append((time.perf_counter_ns() - t0) / 1e6)

        ref_ms = sorted(ref_times)[len(ref_times) // 2]
        our_ms = sorted(our_times)[len(our_times) // 2]
        ratio = ref_ms / our_ms
        self.assertGreaterEqual(
            ratio, 25.0, msg=f"ref={ref_ms:.4f}ms ours={our_ms:.5f}ms ratio={ratio:.1f}x"
        )


if __name__ == "__main__":
    unittest.main()
