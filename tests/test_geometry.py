"""Tests for 2-D edge polyline -> scalar arc-length coordinates."""

import math
import unittest

from seal_ruler import arc_length_coordinates, order_endpoints
from seal_ruler.errors import InvalidCalibrationData


class TestArcLengthCoordinates(unittest.TestCase):
    def test_axis_aligned_polyline(self):
        coords = arc_length_coordinates([(0.0, 0.0), (3.0, 0.0), (3.0, 4.0)])
        self.assertEqual(coords, [0.0, 3.0, 7.0])

    def test_diagonal_segment(self):
        coords = arc_length_coordinates([(0, 0), (3, 4)])
        self.assertAlmostEqual(coords[1], 5.0, places=12)

    def test_curved_chain_accumulates_chords(self):
        pts = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        coords = arc_length_coordinates(pts)
        self.assertAlmostEqual(coords, [0.0, 1.0, 2.0, 3.0], places=12)

    def test_first_coordinate_is_zero_and_monotone(self):
        pts = [(float(i), math.sin(i)) for i in range(10)]
        coords = arc_length_coordinates(pts)
        self.assertEqual(coords[0], 0.0)
        for a, b in zip(coords, coords[1:]):
            self.assertGreaterEqual(b, a)

    def test_duplicate_consecutive_points_allowed(self):
        coords = arc_length_coordinates([(0, 0), (0, 0), (3, 4)])
        self.assertEqual(coords, [0.0, 0.0, 5.0])

    def test_too_few_points_rejected(self):
        with self.assertRaises(InvalidCalibrationData):
            arc_length_coordinates([(0, 0)])
        with self.assertRaises(InvalidCalibrationData):
            arc_length_coordinates([])

    def test_bad_point_rejected(self):
        with self.assertRaises(InvalidCalibrationData):
            arc_length_coordinates([(0, 0), "not-a-point"])
        with self.assertRaises(InvalidCalibrationData):
            arc_length_coordinates([(0, 0), (1, "x")])


class TestOrderEndpoints(unittest.TestCase):
    def test_sorts_descending_input(self):
        self.assertEqual(order_endpoints(90, 10), (10.0, 90.0))
        self.assertEqual(order_endpoints(10, 90), (10.0, 90.0))

    def test_equal_endpoints(self):
        self.assertEqual(order_endpoints(5, 5), (5.0, 5.0))

    def test_non_finite_rejected(self):
        with self.assertRaises(InvalidCalibrationData):
            order_endpoints(0, float("nan"))
        with self.assertRaises(InvalidCalibrationData):
            order_endpoints(float("inf"), 1)


if __name__ == "__main__":
    unittest.main()
