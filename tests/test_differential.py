"""Independent cross-checks and local synthetic-data replay properties.

1. ``project_wrap_combo`` (critical-scale sweep) is compared against an
   independently written generic half-plane vertex enumeration oracle on
   deterministic rational inputs.
2. Deterministically generated synthetic sessions with known ground-truth
   distance / scale / delays are replayed through the public API: the true
   distance must always belong to the reported union, and setting the radius
   to the union maximum must admit (closed boundary semantics).
"""

import pathlib
import random
import sys
import unittest
from fractions import Fraction as F

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from nearfield import Interval, Verdict, assess_nearfield, project_wrap_combo  # noqa: E402


def vertex_oracle(elapsed, *, tick_lo, tick_hi, speed, delay_lo, delay_hi):
    """Independent projection: enumerate pairwise intersections of all
    constraint boundary lines in (s, D) and keep feasible vertices."""
    hv = speed / 2
    # Constraints written as  a*s + b*D + c >= 0.
    cons = [
        (F(1), F(0), -tick_lo),       # s >= lo
        (F(-1), F(0), tick_hi),       # s <= hi
        (F(0), F(1), F(0)),           # D >= 0
    ]
    for e in elapsed:
        k = hv * F(e)
        cons.append((-k, F(1), hv * delay_hi))   # D >= k*s - hv*delay_hi
        cons.append((k, F(-1), -hv * delay_lo))    # D <= k*s - hv*delay_lo

    d_values = []
    for i in range(len(cons)):
        a1, b1, c1 = cons[i]
        for j in range(i + 1, len(cons)):
            a2, b2, c2 = cons[j]
            det = a1 * b2 - a2 * b1
            if det == 0:
                continue
            # a1*s + b1*D = -c1 ; a2*s + b2*D = -c2
            s = ((-c1) * b2 - b1 * (-c2)) / det
            d = (a1 * (-c2) - (-c1) * a2) / det
            if all(a * s + b * d + c >= 0 for a, b, c in cons):
                d_values.append(d)
    if not d_values:
        return None
    return Interval(min(d_values), max(d_values))


class TestProjectionDifferential(unittest.TestCase):
    def test_sweep_matches_vertex_oracle_on_fixed_cases(self):
        cases = [
            # (elapsed, s_lo, s_hi, v, p_lo, p_hi)
            ([200], F(1, 10**9), F(1, 10**9), F(300_000_000), F(1, 10**8), F(1, 5 * 10**7)),
            ([200], F(9, 10**10), F(11, 10**10), F(300_000_000), F(1, 10**8), F(1, 5 * 10**7)),
            ([2, 3], F(1), F(4), F(2), F(0), F(2)),
            ([2, 3], F(1), F(2), F(2), F(0), F(1)),
            ([5, 6], F(1), F(1), F(2), F(0), F(2)),
            ([15, 16], F(1), F(1), F(2), F(0), F(2)),
            ([5, 16], F(1), F(1), F(2), F(0), F(2)),   # infeasible combo
            ([0], F(1, 1000), F(1, 1000), F(2), F(0), F(0)),
            ([0], F(1, 1000), F(1, 1000), F(2), F(1, 100), F(1, 10)),  # infeasible
            ([10, 110], F(1, 2), F(3, 2), F(3), F(1, 4), F(1, 2)),
        ]
        for idx, case in enumerate(cases):
            with self.subTest(case=idx):
                got = project_wrap_combo(
                    case[0], tick_lo=case[1], tick_hi=case[2],
                    speed=case[3], delay_lo=case[4], delay_hi=case[5],
                )
                expected = vertex_oracle(
                    case[0], tick_lo=case[1], tick_hi=case[2],
                    speed=case[3], delay_lo=case[4], delay_hi=case[5],
                )
                if expected is None:
                    self.assertIsNone(got)
                else:
                    self.assertIsNotNone(got)
                    self.assertEqual(got.low, expected.low)
                    self.assertEqual(got.high, expected.high)

    def test_sweep_matches_vertex_oracle_on_random_rational_cases(self):
        rng = random.Random(54678)
        for trial in range(120):
            n_rounds = rng.randint(1, 4)
            elapsed = [rng.randint(0, 60) for _ in range(n_rounds)]
            s_lo = F(rng.randint(1, 5), rng.randint(1, 20))
            s_hi = s_lo + F(rng.randint(0, 8), rng.randint(1, 20))
            speed = F(rng.randint(1, 20))
            p_lo = F(rng.randint(0, 10), rng.randint(1, 10))
            p_hi = p_lo + F(rng.randint(0, 10), rng.randint(1, 10))
            got = project_wrap_combo(
                elapsed, tick_lo=s_lo, tick_hi=s_hi, speed=speed,
                delay_lo=p_lo, delay_hi=p_hi,
            )
            expected = vertex_oracle(
                elapsed, tick_lo=s_lo, tick_hi=s_hi, speed=speed,
                delay_lo=p_lo, delay_hi=p_hi,
            )
            if expected is None:
                self.assertIsNone(got, msg=f"trial {trial}: {elapsed}")
            else:
                self.assertIsNotNone(got, msg=f"trial {trial}: {elapsed}")
                self.assertEqual((got.low, got.high), (expected.low, expected.high),
                                 msg=f"trial {trial}: {elapsed}")


class TestSyntheticGroundTruthReplay(unittest.TestCase):
    def test_known_session_is_recovered_and_radius_boundary_admits(self):
        rng = random.Random(20261204)
        for trial in range(80):
            m = rng.choice([100, 256, 1000, 10**6])
            w_bound = rng.randint(0, 3)
            n_rounds = rng.randint(1, 4)
            v = F(rng.choice([1, 2, 3, 10, 300_000_000]))
            s_true = F(rng.randint(1, 5), rng.randint(2, 12))  # seconds/tick

            # Pick a common true distance, integer elapsed ticks and derive the
            # per-round processing delays; then choose the calibrated interval
            # to contain all of them (with rational margins).
            d_true = F(rng.randint(1, 50))
            e_list = [rng.randint(2, 60) for _ in range(n_rounds)]
            p_list = [e * s_true - 2 * d_true / v for e in e_list]
            if any(p < 0 for p in p_list):
                continue

            p_lo = min(p_list)
            p_hi = max(p_list) + F(rng.randint(0, 4), rng.randint(1, 8))
            s_lo = max(F(1, 10**6), s_true - F(rng.randint(0, 2), 10))
            s_hi = s_true + F(rng.randint(0, 2), 10)

            # E_i < m here, so no modulus period is crossed; choose challenge
            # residues far enough from the boundary that b = a + E stays a
            # valid residue and the w=0 candidate reproduces E_i exactly.
            rounds = []
            for e in e_list:
                a = rng.randint(0, m - e - 1)
                b = a + e
                rounds.append((a, b))

            report = assess_nearfield(
                rounds,
                modulus=m,
                tick_range=(s_lo, s_hi),
                processing_delay=(p_lo, p_hi),
                speed=v,
                max_wraps=w_bound,
                admission_radius=F(10**20),  # above every wrap-band upper bound
            )
            self.assertEqual(report.verdict, Verdict.ADMIT, msg=f"trial {trial}")
            self.assertTrue(
                any(iv.contains(d_true) for iv in report.intervals),
                msg=f"trial {trial}: true D={d_true} not in {report.intervals}",
            )

            # Radius exactly at the union maximum must admit (closed boundary).
            report_max = assess_nearfield(
                rounds,
                modulus=m,
                tick_range=(s_lo, s_hi),
                processing_delay=(p_lo, p_hi),
                speed=v,
                max_wraps=w_bound,
                admission_radius=report.max_distance,
            )
            self.assertEqual(report_max.verdict, Verdict.ADMIT, msg=f"trial {trial} max")

            # Radius strictly below the union minimum can never admit.
            if report.min_distance is not None and report.min_distance > 0:
                report_small = assess_nearfield(
                    rounds,
                    modulus=m,
                    tick_range=(s_lo, s_hi),
                    processing_delay=(p_lo, p_hi),
                    speed=v,
                    max_wraps=w_bound,
                    admission_radius=report.min_distance - F(1, 1000),
                )
                self.assertNotEqual(report_small.verdict, Verdict.ADMIT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
