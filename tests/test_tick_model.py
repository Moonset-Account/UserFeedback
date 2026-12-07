"""Tests for the literal tick true-coordinate interval model.

These tests encode hand-derived answers, including the interleaving case where
two endpoints sit in adjacent cells sharing a tick: naive interval subtraction
over the two endpoint envelopes gives wrong (too wide / shifted) bounds,
while the joint linear program gives the exact attainable extrema.
"""

import unittest

from seal_ruler import RulerCalibration
from seal_ruler.errors import IncompatibleCalibration, InvalidCalibrationData


class TestTickModelExactMapping(unittest.TestCase):
    def test_degenerate_intervals_recover_exact_ruler(self):
        pixels = [0.0, 10.0, 20.0, 30.0]
        ticks = [(10.0 * i, 10.0 * i) for i in range(4)]
        cal = RulerCalibration.from_tick_intervals(pixels, ticks)
        # Same cell.
        b = cal.distance_bounds(2, 8)
        self.assertAlmostEqual(b.lower, 6.0, places=10)
        self.assertAlmostEqual(b.upper, 6.0, places=10)
        # Crossing two cells.
        b = cal.distance_bounds(5, 25)
        self.assertAlmostEqual(b.lower, 20.0, places=10)
        self.assertAlmostEqual(b.upper, 20.0, places=10)
        # Full span at knots.
        b = cal.distance_bounds(0, 30)
        self.assertAlmostEqual((b.lower, b.upper), (30.0, 30.0), places=10)

    def test_single_tick_interval_same_cell(self):
        # p=[0,10]; T0 exactly 0; T1 in [9,11].  (2,8) covers 0.6 of cell.
        cal = RulerCalibration.from_tick_intervals(
            [0.0, 10.0], [(0.0, 0.0), (9.0, 11.0)]
        )
        b = cal.distance_bounds(2, 8)
        self.assertAlmostEqual(b.lower, 5.4, places=10)
        self.assertAlmostEqual(b.upper, 6.6, places=10)

    def test_tick_records_builder(self):
        cal = RulerCalibration.from_tick_records(
            [(0.0, 0.0, 0.0), (10.0, 9.0, 11.0)],
        )
        self.assertEqual(cal.n_ticks, 2)
        b = cal.distance_bounds(0, 10)
        self.assertAlmostEqual(b.lower, 9.0)
        self.assertAlmostEqual(b.upper, 11.0)

    def test_absolute_endpoint_coordinate_bounds(self):
        cal = RulerCalibration.from_tick_intervals(
            [0.0, 10.0, 20.0], [(0.0, 0.0), (9.0, 11.0), (19.0, 21.0)]
        )
        # f(9) = 0.1*T0 + 0.9*T1 -> [8.1, 9.9].
        b = cal.endpoint_coordinate_bounds(9)
        self.assertAlmostEqual(b.lower, 8.1, places=10)
        self.assertAlmostEqual(b.upper, 9.9, places=10)
        # Cell-length calibration has no absolute origin.
        cell_cal = RulerCalibration.from_cell_lengths(
            [0.0, 10.0], [(9.0, 11.0)]
        )
        with self.assertRaises(InvalidCalibrationData):
            cell_cal.endpoint_coordinate_bounds(5)


class TestInterleavingAdjacentCells(unittest.TestCase):
    def setUp(self):
        # Two cells of width 10; T0 fixed at 0, T1 in [9,11], T2 in [19,21].
        self.cal = RulerCalibration.from_tick_intervals(
            [0.0, 10.0, 20.0],
            [(0.0, 0.0), (9.0, 11.0), (19.0, 21.0)],
        )

    def test_shared_knot_cancels_when_symmetric(self):
        # q_a=9 is 1 px before the shared tick (s_a=0.9); q_b=11 is 1 px
        # after it (s_b=0.1).  The shared knot T1 has coefficient
        # (1-s_b)-s_a = 0 in the gap; D = 0.1*T2 exactly -> [1.9, 2.1].
        b = self.cal.distance_bounds(9, 11)
        self.assertAlmostEqual(b.lower, 1.9, places=10)
        self.assertAlmostEqual(b.upper, 2.1, places=10)
        # Document why naive endpoint-envelope subtraction is wrong here:
        # it would report ~[0.1, 3.9], which is NOT jointly attainable.
        wx = self.cal.interpolation_weights(9)
        wy = self.cal.interpolation_weights(11)
        alpha = [wy[k] - wx[k] for k in range(3)]
        self.assertAlmostEqual(alpha[1], 0.0, places=12)
        self.assertAlmostEqual(alpha[0], -0.1, places=12)
        self.assertAlmostEqual(alpha[2], 0.1, places=12)

    def test_shared_knot_remains_coupled_asymmetric(self):
        # q_a=8 (s_a=0.8), q_b=14 (s_b=0.4).
        # D = -0.2*T1 + 0.4*T2 -> min 5.4 (T1=11,T2=19), max 6.6 (T1=9,T2=21).
        b = self.cal.distance_bounds(8, 14)
        self.assertAlmostEqual(b.lower, 5.4, places=10)
        self.assertAlmostEqual(b.upper, 6.6, places=10)

    def test_query_spanning_all_cells_uses_all_knots(self):
        b = self.cal.distance_bounds(0, 20)
        # D = T2 - T0 = T2 in [19, 21] (T0 fixed).
        self.assertAlmostEqual(b.lower, 19.0, places=10)
        self.assertAlmostEqual(b.upper, 21.0, places=10)


class TestTickCapCoupling(unittest.TestCase):
    def test_cap_tightens_same_cell_bounds(self):
        # T0=0 fixed, T2=20 fixed, T1 in [9,11].  Cap kappa=0.1 on
        # |r1-r0| with w=10: |2 - 0.2*T1| <= 0.1  ->  T1 in [9.5, 10.5].
        # Same-cell pair (2,8) spans fraction 0.6 of cell 0:
        # D = 0.6*T1 -> [5.7, 6.3].
        cal = RulerCalibration.from_tick_intervals(
            [0.0, 10.0, 20.0],
            [(0.0, 0.0), (9.0, 11.0), (20.0, 20.0)],
            ratio_change_limit=0.1,
            change_mode="absolute",
        )
        b = cal.distance_bounds(2, 8)
        self.assertAlmostEqual(b.lower, 5.7, places=9)
        self.assertAlmostEqual(b.upper, 6.3, places=9)
        r_low, r_high = cal.ratio_bounds()
        self.assertAlmostEqual(r_low[0], 0.95, places=8)
        self.assertAlmostEqual(r_high[0], 1.05, places=8)
        self.assertAlmostEqual(r_low[1], 0.95, places=8)
        self.assertAlmostEqual(r_high[1], 1.05, places=8)

    def test_cap_makes_calibration_incompatible(self):
        # Intervals force adjacent ratios ~0.5 and ~0.1 (jump ~0.4) but the
        # cap allows only 0.01 -> no feasible PL calibration.
        with self.assertRaises(IncompatibleCalibration):
            RulerCalibration.from_tick_intervals(
                [0.0, 100.0, 200.0],
                [(0.0, 0.1), (50.0, 50.2), (60.0, 60.2)],
                ratio_change_limit=0.01,
                change_mode="absolute",
            )

    def test_relative_cap_tick_model(self):
        # Exact-ish chain: pixels equal widths 10; nominal true ticks
        # 0, 10, 20 with tiny intervals; eta=0.0 (ratios must be equal) is
        # feasible because all nominal ratios are exactly 1.
        cal = RulerCalibration.from_tick_intervals(
            [0.0, 10.0, 20.0],
            [(0.0, 0.0), (9.99, 10.01), (19.99, 20.01)],
            ratio_change_limit=0.0,
            change_mode="relative",
        )
        b = cal.distance_bounds(0, 20)
        # T2 must equal 2*T1-ish with equal ratios r0=r1 => T2=2*T1 and
        # T1 in [9.99,10.01]; with T0=0 the full gap is T2 in a narrow
        # joint range around 20.
        self.assertGreater(b.lower, 19.9)
        self.assertLess(b.upper, 20.1)

    def test_suggest_absolute_cap(self):
        cal = RulerCalibration.from_tick_intervals(
            [0.0, 50.0, 98.0, 144.0],
            [(0.0, 0.0), (10.0, 10.0), (20.0, 20.0), (30.0, 30.0)],
        )
        cap = cal.suggest_absolute_cap([0, 10, 20, 30])
        # ratios: 10/50=0.2, 10/48~0.20833, 10/46~0.21739 -> max diff ~0.00906
        self.assertAlmostEqual(cap, abs(10 / 46 - 10 / 48), places=12)


if __name__ == "__main__":
    unittest.main()
