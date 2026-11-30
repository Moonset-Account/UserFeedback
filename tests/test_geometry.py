"""Unit tests for the exact planar geometry layer."""

import unittest
from fractions import Fraction

from redact_accept import (
    Affine,
    GeometryError,
    Rect,
    subtract,
    subtract_many,
    total_area,
    is_integral,
)


class RectTests(unittest.TestCase):
    def test_construct_normalises_numbers(self):
        r = Rect.of("1", 2, Fraction(3, 1), 4.0)
        self.assertEqual(r, Rect(1, 2, 3, 4))
        self.assertEqual(r.right, 4)
        self.assertEqual(r.bottom, 6)
        self.assertEqual(r.area, 12)

    def test_negative_extent_is_rejected(self):
        with self.assertRaises(GeometryError):
            Rect.of(0, 0, -1, 1)
        with self.assertRaises(GeometryError):
            Rect.of(0, 0, 1, -2)

    def test_intersect_returns_none_on_touching_edge(self):
        a = Rect(0, 0, 4, 4)
        b = Rect(4, 0, 4, 4)
        self.assertIsNone(a.intersect(b))
        self.assertTrue(a.touches(b))

    def test_intersect_positive_area(self):
        a = Rect(0, 0, 4, 4)
        b = Rect(2, 2, 4, 4)
        self.assertEqual(a.intersect(b), Rect(2, 2, 2, 2))

    def test_contains(self):
        outer = Rect(0, 0, 10, 10)
        self.assertTrue(outer.contains(Rect(1, 1, 2, 2)))
        self.assertTrue(outer.contains(outer))
        self.assertFalse(outer.contains(Rect(9, 9, 2, 2)))


class AffineTests(unittest.TestCase):
    def test_identity_does_not_move_points(self):
        self.assertEqual(Affine.identity().apply(3, 7), (3, 7))

    def test_translate(self):
        m = Affine.translate(5, -2)
        self.assertEqual(m.apply(1, 1), (6, -1))

    def test_rotate_quarter_about_origin(self):
        m = Affine.rotate_quarter(90)
        # (1, 0) -> (0, 1);  (0, 1) -> (-1, 0)
        self.assertEqual(m.apply(1, 0), (0, 1))
        self.assertEqual(m.apply(0, 1), (-1, 0))

    def test_rotate_about_pivot_is_fixed_point(self):
        m = Affine.rotate_quarter(90, around=[10, 10])
        self.assertEqual(m.apply(10, 10), (10, 10))

    def test_rotate_rejects_non_right_angle(self):
        with self.assertRaises(GeometryError):
            Affine.rotate_quarter(45)
        with self.assertRaises(GeometryError):
            Affine.rotate_quarter("17")

    def test_composition_order(self):
        # translate then rotate is not the same as rotate then translate.
        t = Affine.translate(5, 0)
        r = Affine.rotate_quarter(90)
        self.assertEqual((r @ t).apply(0, 0), (0, 5))
        self.assertEqual((t @ r).apply(0, 0), (5, 0))

    def test_transform_rect_after_quarter_turn(self):
        # translate(10,0) then rotate 90 about the origin
        m = Affine.rotate_quarter(90) @ Affine.translate(10, 0)
        box = m.transform_rect(Rect(0, 0, 4, 2))
        # corners (10,0),(14,0),(10,2),(14,2) -> (0,10),(0,14),(-2,10),(-2,14)
        self.assertEqual(box, Rect(-2, 10, 2, 4))

    def test_determinant_of_rotation_is_one(self):
        self.assertEqual(Affine.rotate_quarter(270).determinant, 1)


class SubtractTests(unittest.TestCase):
    def test_subtract_no_overlap_returns_original(self):
        r = Rect(0, 0, 4, 4)
        self.assertEqual(subtract(r, Rect(10, 10, 2, 2)), [r])

    def test_subtract_full_cover_leaves_nothing(self):
        self.assertEqual(subtract(Rect(0, 0, 4, 4), Rect(-1, -1, 10, 10)), [])

    def test_subtract_corner_leaves_l_shape(self):
        parts = subtract(Rect(0, 0, 4, 4), Rect(0, 0, 2, 2))
        self.assertEqual(total_area(parts), 12)
        # No part may overlap the removed corner.
        for p in parts:
            self.assertIsNone(p.intersect(Rect(0, 0, 2, 2)))

    def test_subtract_centre_leaves_four_bars(self):
        parts = subtract(Rect(0, 0, 6, 6), Rect(2, 2, 2, 2))
        self.assertEqual(len(parts), 4)
        self.assertEqual(total_area(parts), 32)

    def test_subtract_many_disjoint_keeps_area(self):
        base = Rect(0, 0, 10, 10)
        cutters = [Rect(0, 0, 2, 2), Rect(8, 8, 2, 2), Rect(4, 4, 2, 2)]
        parts = subtract_many(base, cutters)
        self.assertEqual(total_area(parts), 100 - 3 * 4)
        for p in parts:
            for c in cutters:
                self.assertIsNone(p.intersect(c))

    def test_subtract_is_exact_with_fractions(self):
        parts = subtract(Rect(0, 0, 1, 1), Rect(0, 0, Fraction(1, 3), 1))
        self.assertEqual(total_area(parts), Fraction(2, 3))


class IntegralTests(unittest.TestCase):
    def test_is_integral(self):
        self.assertTrue(is_integral(Fraction(4, 2)))
        self.assertFalse(is_integral(Fraction(1, 2)))


if __name__ == "__main__":
    unittest.main()
