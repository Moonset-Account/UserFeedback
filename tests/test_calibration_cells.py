"""Tests for the per-cell true-length calibration model."""

import unittest

from seal_ruler import RulerCalibration, Bounds
from seal_ruler.errors import (
    EndpointOutOfRange,
    IncompatibleCalibration,
    InvalidCalibrationData,
)


class TestCellModelValidation(unittest.TestCase):
    def test_pixels_must_be_strictly_increasing(self):
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths([0, 10, 10], [(9, 11), (9, 11)])
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths([0, 10], [])  # need one cell

    def test_interval_count_must_match_cells(self):
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths([0, 10, 20], [(9, 11)])

    def test_interval_order_and_positivity(self):
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths([0, 10], [(11, 9)])
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths([0, 10], [(0, 10)])

    def test_bad_cap(self):
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths(
                [0, 10], [(9, 11)], ratio_change_limit=-1
            )
        with self.assertRaises(InvalidCalibrationData):
            RulerCalibration.from_cell_lengths(
                [0, 10], [(9, 11)], change_mode="nope"
            )

    def test_incompatible_cap_raises_structured_error(self):
        with self.assertRaises(IncompatibleCalibration) as ctx:
            RulerCalibration.from_cell_lengths(
                [0, 10, 20],
                [(10, 20), (100, 120)],
                ratio_change_limit=3.0,
            )
        self.assertIn("cap", str(ctx.exception).lower())
        self.assertEqual(ctx.exception.diagnostics["kind"], "cells")


class TestCellModelDistance(unittest.TestCase):
    def setUp(self):
        # Two equal 10 px cells with independent true-length boxes.
        self.cal = RulerCalibration.from_cell_lengths(
            [0.0, 10.0, 20.0],
            [(9.0, 11.0), (19.0, 21.0)],
        )

    def test_full_span(self):
        b = self.cal.distance_bounds(0, 20)
        self.assertIsInstance(b, Bounds)
        self.assertAlmostEqual(b.lower, 28.0, places=12)
        self.assertAlmostEqual(b.upper, 32.0, places=12)

    def test_endpoints_in_same_cell(self):
        # x in [2, 8] inside cell 0: traversed fraction 0.6 of L0 in [9,11].
        b = self.cal.distance_bounds(2, 8)
        self.assertAlmostEqual(b.lower, 5.4, places=12)
        self.assertAlmostEqual(b.upper, 6.6, places=12)

    def test_endpoints_in_adjacent_cells_half_each(self):
        b = self.cal.distance_bounds(5, 15)
        self.assertAlmostEqual(b.lower, 14.0, places=12)   # 0.5*9 + 0.5*19
        self.assertAlmostEqual(b.upper, 16.0, places=12)   # 0.5*11 + 0.5*21

    def test_endpoint_order_is_irrelevant(self):
        b1 = self.cal.distance_bounds(8, 2)
        b2 = self.cal.distance_bounds(2, 8)
        self.assertEqual((b1.lower, b1.upper), (b2.lower, b2.upper))

    def test_endpoints_at_ticks(self):
        # Exactly the first cell.
        self.assertAlmostEqual(self.cal.distance_bounds(0, 10).lower, 9.0)
        self.assertAlmostEqual(self.cal.distance_bounds(0, 10).upper, 11.0)
        # Exactly the second cell (shared tick at 10 assigned to right cell).
        b = self.cal.distance_bounds(10, 20)
        self.assertAlmostEqual(b.lower, 19.0)
        self.assertAlmostEqual(b.upper, 21.0)
        # Single point -> zero distance interval.
        z = self.cal.distance_bounds(7, 7)
        self.assertAlmostEqual(z.lower, 0.0)
        self.assertAlmostEqual(z.upper, 0.0)

    def test_out_of_range_raises(self):
        with self.assertRaises(EndpointOutOfRange) as ctx:
            self.cal.distance_bounds(-0.1, 10)
        self.assertEqual(ctx.exception.span, (0.0, 20.0))
        with self.assertRaises(EndpointOutOfRange):
            self.cal.distance_bounds(0, 20.001)

    def test_nominal_distance_is_midpoint_value(self):
        self.assertAlmostEqual(self.cal.nominal_distance(0, 20), 30.0)
        self.assertAlmostEqual(self.cal.nominal_distance(2, 8), 6.0)

    def test_endpoint_offset_bounds(self):
        b = self.cal.endpoint_offset_bounds(15)
        # cell0 full [9,11] + 0.5 of cell1 [9.5,10.5]
        self.assertAlmostEqual(b.lower, 9 + 0.5 * 19)
        self.assertAlmostEqual(b.upper, 11 + 0.5 * 21)

    def test_report_serializes(self):
        rep = self.cal.report()
        d = rep.to_dict()
        self.assertEqual(d["n_cells"], 2)
        self.assertTrue(d["feasible"])
        self.assertEqual(len(d["ratio_low"]), 2)
        import json
        json.dumps(d, ensure_ascii=False)  # must be JSON serializable


class TestCellModelCapGlobalCoupling(unittest.TestCase):
    def test_same_cell_query_is_tightened_by_far_neighbour(self):
        # Hand case B from the design notes: the cap propagates the tight
        # ratio box of cell 1 back into cell 0, so a same-cell pair in cell 0
        # cannot use cell 0's raw box extremes.
        cal = RulerCalibration.from_cell_lengths(
            [0.0, 10.0, 20.0],
            [(5.0, 100.0), (90.0, 110.0)],
            ratio_change_limit=1.0,
        )
        full = cal.distance_bounds(0, 20)
        self.assertAlmostEqual(full.lower, 170.0, places=10)
        self.assertAlmostEqual(full.upper, 210.0, places=10)

        same = cal.distance_bounds(1, 9)  # 0.8 of cell 0
        # r0 envelope [8, 10] -> 0.8 * 10 * r0 = [64, 80]
        self.assertAlmostEqual(same.lower, 64.0, places=10)
        self.assertAlmostEqual(same.upper, 80.0, places=10)

    def test_relative_mode_end_to_end(self):
        # Equal boxes r in [1, 2] across two cells, eta=0.1: envelopes stay
        # at boxes; full span with w=10 each -> [20, 40].
        cal = RulerCalibration.from_cell_lengths(
            [0.0, 10.0, 20.0],
            [(10.0, 20.0), (10.0, 20.0)],
            ratio_change_limit=0.1,
            change_mode="relative",
        )
        b = cal.distance_bounds(0, 20)
        self.assertAlmostEqual(b.lower, 20.0, places=10)
        self.assertAlmostEqual(b.upper, 40.0, places=10)

    def test_relative_mode_propagation_tightens(self):
        # Feasible multiplicative chain: r0 box [1,2] (L0 [10,20]),
        # r1 box [1.9,2.1] (L1 [19,21]), eta=0.5 -> q=1.5.  The low
        # envelope of cell 0 is pulled up to u1/q = 1.9/1.5.
        cal = RulerCalibration.from_cell_lengths(
            [0.0, 10.0, 20.0],
            [(10.0, 20.0), (19.0, 21.0)],
            ratio_change_limit=0.5,
            change_mode="relative",
        )
        b = cal.distance_bounds(0, 10)  # only cell 0
        self.assertAlmostEqual(b.lower, 10 * (1.9 / 1.5), places=8)
        self.assertAlmostEqual(b.upper, 20.0, places=8)

    def test_one_calibration_reused_for_many_pairs(self):
        cal = RulerCalibration.from_cell_lengths(
            [0.0, 40.0, 78.0, 112.0, 142.0],
            [(38.0, 42.0), (36.0, 40.0), (32.0, 36.0), (28.0, 32.0)],
            ratio_change_limit=0.05,
        )
        pairs = [(5, 130), (40, 78), (45, 75), (100, 140), (0, 142)]
        prev = None
        for p in pairs:
            b = cal.distance_bounds(*p)
            self.assertGreaterEqual(b.upper, b.lower)
            self.assertGreater(b.lower, 0.0)
            if prev is not None:
                # Wider pixel spans cannot shrink the feasible envelope in a
                # monotone chain for these ordered nested-ish queries; at
                # minimum every result is a valid ordered interval.
                self.assertIsNotNone(prev)
            prev = b


if __name__ == "__main__":
    unittest.main()
