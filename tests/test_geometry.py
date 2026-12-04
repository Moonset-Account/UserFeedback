"""Tests for the exact integer geometry core."""

import unittest
from fractions import Fraction

from vector_boundary.geometry import (
    COLLINEAR_OVERLAP,
    ENDPOINT_TOUCH,
    NO_INTERSECTION,
    PROPER_CROSS,
    abs_area2,
    cross,
    interior_witness,
    is_simple_ring,
    point_in_ring,
    polygon_contains_polygon,
    segment_intersection_kind,
    shoelace2,
)


class TestCrossAndArea(unittest.TestCase):
    def test_cross_known_triangle(self):
        # Triangle (0,0),(1,0),(0,1): signed doubled area = 1.
        self.assertEqual(cross((0, 0), (1, 0), (0, 1)), 1)
        self.assertEqual(shoelace2([(0, 0), (1, 0), (0, 1)]), 1)
        self.assertEqual(abs_area2([(0, 0), (1, 0), (0, 1)]), 1)

    def test_rectangle_area(self):
        rect = [(0, 0), (10, 0), (10, 7), (0, 7)]
        self.assertEqual(shoelace2(rect), 140)
        self.assertEqual(abs_area2(rect), 140)

    def test_clockwise_orientation_negative(self):
        cw = [(0, 0), (0, 7), (10, 7), (10, 0)]
        self.assertLess(shoelace2(cw), 0)
        self.assertEqual(abs_area2(cw), 140)


class TestSegmentIntersection(unittest.TestCase):
    def test_proper_cross(self):
        self.assertEqual(
            segment_intersection_kind((0, 0), (2, 2), (0, 2), (2, 0)),
            PROPER_CROSS,
        )

    def test_no_intersection(self):
        self.assertEqual(
            segment_intersection_kind((0, 0), (1, 0), (2, 1), (3, 1)),
            NO_INTERSECTION,
        )

    def test_endpoint_touch(self):
        # T-junction: vertical segment ends on horizontal segment interior.
        self.assertEqual(
            segment_intersection_kind((0, 0), (2, 0), (1, 0), (1, 1)),
            ENDPOINT_TOUCH,
        )
        # Shared endpoint.
        self.assertEqual(
            segment_intersection_kind((0, 0), (1, 0), (1, 0), (1, 1)),
            ENDPOINT_TOUCH,
        )

    def test_collinear_overlap(self):
        self.assertEqual(
            segment_intersection_kind((0, 0), (4, 0), (2, 0), (6, 0)),
            COLLINEAR_OVERLAP,
        )
        # Collinear but disjoint.
        self.assertEqual(
            segment_intersection_kind((0, 0), (1, 0), (2, 0), (3, 0)),
            NO_INTERSECTION,
        )


class TestPointInRing(unittest.TestCase):
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]

    def test_inside_outside_boundary(self):
        self.assertEqual(point_in_ring((5, 5), self.square), "inside")
        self.assertEqual(point_in_ring((-1, 5), self.square), "outside")
        self.assertEqual(point_in_ring((5, 0), self.square), "boundary")
        self.assertEqual(point_in_ring((0, 5), self.square), "boundary")
        self.assertEqual(point_in_ring((10, 10), self.square), "boundary")

    def test_orientation_independent(self):
        cw = list(reversed(self.square))
        self.assertEqual(point_in_ring((5, 5), cw), "inside")
        self.assertEqual(point_in_ring((5, 0), cw), "boundary")

    def test_rational_point_exact(self):
        # Midpoint of the diagonal of the square is rational and inside.
        mid = (Fraction(5, 1), Fraction(5, 1))
        self.assertEqual(point_in_ring(mid, self.square), "inside")
        # A rational point exactly on the diagonal edge (0,0)-(10,10).
        on_diag = (Fraction(5, 2), Fraction(5, 2))
        diag_ring = [(0, 0), (10, 0), (10, 10)]
        self.assertEqual(point_in_ring(on_diag, diag_ring), "boundary")

    def test_notched_ring_classification(self):
        # Rectangle with a top rectangular notch (the headline geometry).
        ring = [
            (0, 0), (12, 0), (12, 10), (11, 10), (11, 7), (8, 7),
            (8, 10), (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
        ]
        # Notch B void point is outside the ring.
        self.assertEqual(point_in_ring((9, 8), ring), "outside")
        # Main body point is inside.
        self.assertEqual(point_in_ring((6, 2), ring), "inside")
        # Notch bottom edge is boundary.
        self.assertEqual(point_in_ring((9, 7), ring), "boundary")


class TestSimpleRing(unittest.TestCase):
    def test_square_simple(self):
        self.assertTrue(is_simple_ring([(0, 0), (1, 0), (1, 1), (0, 1)]))

    def test_consecutive_collinear_allowed(self):
        ring = [(0, 0), (1, 0), (2, 0), (2, 2), (0, 2)]
        self.assertTrue(is_simple_ring(ring))

    def test_bowtie_not_simple(self):
        bowtie = [(0, 0), (2, 2), (0, 2), (2, 0)]
        self.assertFalse(is_simple_ring(bowtie))

    def test_duplicate_rejected(self):
        self.assertFalse(is_simple_ring([(0, 0), (1, 0), (1, 0), (0, 1)]))
        self.assertFalse(is_simple_ring([(0, 0), (1, 0)]))


class TestContainment(unittest.TestCase):
    R12 = [
        (0, 0), (12, 0), (12, 10), (11, 10), (11, 7), (8, 7),
        (8, 10), (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
    ]
    # Both notches filled -> full rectangle (subsequence chord version).
    filled = [(0, 0), (12, 0), (12, 10), (11, 10), (8, 10),
              (4, 10), (1, 10), (0, 10)]
    # A chord that cuts off a convex corner (drops (12,10)).
    cut_corner = [(0, 0), (12, 0), (11, 10), (8, 10), (4, 10),
                  (1, 10), (0, 10)]

    def test_filled_notches_contains_original(self):
        self.assertTrue(polygon_contains_polygon(self.filled, self.R12))

    def test_cut_corner_does_not_contain(self):
        self.assertFalse(polygon_contains_polygon(self.cut_corner, self.R12))

    def test_hole_inside_outer(self):
        hole = [(4, 1), (9, 1), (6, 5)]
        self.assertTrue(polygon_contains_polygon(self.R12, hole))

    def test_interior_witness_is_inside(self):
        w = interior_witness(self.R12)
        self.assertIsNotNone(w)
        self.assertEqual(point_in_ring(w, self.R12), "inside")


if __name__ == "__main__":
    unittest.main()
