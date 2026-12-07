"""Independent oracle cross-checks against SciPy HiGHS when SciPy exists.

The library itself is stdlib-only; this test module is skipped in environments
without SciPy.  In the verification environment of this workspace SciPy is
present, so ``python3 -m unittest discover -s tests -v`` actually executes
these randomized comparisons (seeded for reproducibility).  They guard the
hand-derived formulations against an independent LP implementation.
"""

import importlib.util
import random
import unittest

HAS_SCIPY = importlib.util.find_spec("scipy") is not None

if HAS_SCIPY:  # pragma: no cover - exercised in this workspace
    import numpy as _np
    from scipy.optimize import linprog as _scipy_linprog


@unittest.skipUnless(HAS_SCIPY, "scipy not installed; optional oracle skipped")
class TestScipyOracle(unittest.TestCase):
    def _linprog(self, c, A, b, bounds):
        return _scipy_linprog(
            c,
            A_ub=_np.array(A, dtype=float) if A else None,
            b_ub=_np.array(b, dtype=float) if b else None,
            bounds=bounds,
            method="highs",
        )

    def test_simplex_matches_scipy_random_lps(self):
        from seal_ruler.solver import solve_lp_min
        rng = random.Random(777)
        for t in range(120):
            n = rng.randint(1, 6)
            m = rng.randint(0, 7)
            c = [rng.uniform(-3, 3) for _ in range(n)]
            bounds = []
            for _ in range(n):
                lo = rng.uniform(-5, 5)
                bounds.append((lo, lo + rng.uniform(0.05, 4)))
            A = [[rng.uniform(-1.5, 1.5) for _ in range(n)] for _ in range(m)]
            b = [rng.uniform(-3, 6) for _ in range(m)]
            mine = solve_lp_min(c, A, b, bounds)
            ref = self._linprog(c, A, b, bounds)
            if mine.status == "infeasible":
                self.assertFalse(ref.success, f"trial {t}: simplex said infeasible")
                continue
            self.assertEqual(mine.status, "optimal", f"trial {t}: {mine.status}")
            self.assertTrue(ref.success, f"trial {t}: scipy {ref.message}")
            self.assertAlmostEqual(
                mine.objective, ref.fun,
                delta=1e-7 * max(1.0, abs(ref.fun)),
                msg=f"trial {t}: {mine.objective} vs {ref.fun}",
            )

    def test_tick_calibration_bounds_match_scipy(self):
        from seal_ruler.calibration import RulerCalibration
        from seal_ruler.errors import IncompatibleCalibration
        rng = random.Random(888)
        checked = 0
        for t in range(120):
            n_cells = rng.randint(1, 6)
            p = [0.0]
            for _ in range(n_cells):
                p.append(p[-1] + rng.uniform(0.5, 3.0))
            step = rng.uniform(1.0, 5.0)
            nom = [i * step * rng.uniform(0.85, 1.15) for i in range(n_cells + 1)]
            iv = [
                (nom[i] - rng.uniform(0.0, 0.8), nom[i] + rng.uniform(0.0, 0.8))
                for i in range(n_cells + 1)
            ]
            mode = rng.choice(["absolute", "relative"])
            cap = None if rng.random() < 0.3 else (
                rng.choice([0.0, rng.uniform(0.0, 2.0)])
                if mode == "absolute"
                else rng.choice([0.0, rng.uniform(0.0, 0.6)])
            )
            try:
                cal = RulerCalibration.from_tick_intervals(
                    p, iv, ratio_change_limit=cap, change_mode=mode
                )
            except IncompatibleCalibration:
                continue
            checked += 1
            x1, x2 = sorted((rng.uniform(p[0], p[-1]), rng.uniform(p[0], p[-1])))
            got = cal.distance_bounds(x1, x2)
            wx = cal.interpolation_weights(x1)
            wy = cal.interpolation_weights(x2)
            alpha = [wy[k] - wx[k] for k in range(len(p))]
            A, b, bounds = cal._tick_lp
            rlo = self._linprog(alpha, A, b, bounds)
            rhi = self._linprog([-v for v in alpha], A, b, bounds)
            self.assertTrue(rlo.success and rhi.success)
            self.assertAlmostEqual(got.lower, rlo.fun,
                                   delta=1e-7 * max(1, abs(rlo.fun)))
            self.assertAlmostEqual(got.upper, -rhi.fun,
                                   delta=1e-7 * max(1, abs(rhi.fun)))
        self.assertGreater(checked, 30)

    def test_chain_envelopes_match_scipy(self):
        from seal_ruler.solver import chain_ratio_envelopes
        rng = random.Random(999)
        for t in range(150):
            n = rng.randint(1, 8)
            u = [rng.uniform(0.1, 10.0) for _ in range(n)]
            v = [u[i] + rng.uniform(0.0, 3.0) for i in range(n)]
            mode = rng.choice(["absolute", "relative"])
            cap = rng.choice(
                [None, 0.0, rng.uniform(0.0, 2.0)]
                if mode == "absolute"
                else [None, 0.0, rng.uniform(0.0, 0.6)]
            )
            env = chain_ratio_envelopes(u, v, cap, mode)
            A, b = [], []
            if cap is not None:
                for i in range(n - 1):
                    if mode == "absolute":
                        row = [0.0] * n; row[i] = -1; row[i + 1] = 1
                        A += [row, [-x for x in row]]
                        b += [cap, cap]
                    else:
                        q = 1 + cap
                        r1 = [0.0] * n; r1[i] = -q; r1[i + 1] = 1
                        r2 = [0.0] * n; r2[i] = 1; r2[i + 1] = -q
                        A += [r1, r2]
                        b += [0.0, 0.0]
            ref_lo = self._linprog([1.0] * n, A, b, list(zip(u, v)))
            if not env.feasible:
                self.assertFalse(ref_lo.success)
                continue
            self.assertTrue(ref_lo.success)
            # Pointwise envelopes must bracket the LP optimum for unit weights
            # and equal the weighted extrema for random non-negative weights.
            d = [rng.uniform(0.0, 3.0) for _ in range(n)]
            ref_min = self._linprog(d, A, b, list(zip(u, v)))
            ref_max = self._linprog([-x for x in d], A, b, list(zip(u, v)))
            got_min = sum(d[i] * env.ratio_low[i] for i in range(n))
            got_max = sum(d[i] * env.ratio_high[i] for i in range(n))
            self.assertAlmostEqual(got_min, ref_min.fun,
                                   delta=1e-8 * max(1, abs(ref_min.fun)))
            self.assertAlmostEqual(got_max, -ref_max.fun,
                                   delta=1e-8 * max(1, abs(ref_max.fun)))


if __name__ == "__main__":
    unittest.main()
