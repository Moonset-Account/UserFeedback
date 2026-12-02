"""Tests for exact rational geometry and bilinear footprint math."""

import os
import sys
import unittest
from fractions import Fraction as F

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from atlas_guard.geometry import (  # noqa: E402
    Affine2D,
    Rect,
    bilinear_footprint,
    clamp_cell_to_rect,
    mirror_cell_to_rect,
    repeat_cell_to_rect,
)


class RectTests(unittest.TestCase):
    def test_rect_bounds_and_area(self):
        r = Rect(1, 2, 3, 4)
        self.assertEqual((r.x, r.y, r.x1, r.y1), (1, 2, 4, 6))
        self.assertEqual(r.area, 12)
        self.assertTrue(r.contains_cell(1, 2))
        self.assertTrue(r.contains_cell(3, 5))
        self.assertFalse(r.contains_cell(4, 6))
        self.assertFalse(r.contains_cell(0, 0))

    def test_rect_rejects_non_positive_size(self):
        with self.assertRaises(ValueError):
            Rect(0, 0, 0, 1)
        with self.assertRaises(ValueError):
            Rect(0, 0, 1, -2)

    def test_edge_cells_and_intersection(self):
        r = Rect(1, 2, 3, 4)
        self.assertEqual(r.edge_cells("right"),
                         [(3, 2), (3, 3), (3, 4), (3, 5)])
        self.assertEqual(r.edge_cells("top"),
                         [(1, 2), (2, 2), (3, 2)])
        self.assertTrue(r.intersects(Rect(3, 5, 2, 2)))
        self.assertEqual(r.intersection(Rect(3, 5, 2, 2)), Rect(3, 5, 1, 1))
        self.assertIsNone(r.intersection(Rect(10, 10, 1, 1)))
        self.assertTrue(r.contains_rect(Rect(2, 3, 1, 2)))

    def test_shift(self):
        self.assertEqual(Rect(0, 0, 2, 2).shifted(3, -1), Rect(3, -1, 2, 2))


class AffineTests(unittest.TestCase):
    def test_uv_center_map_lands_on_texel_centers(self):
        rect = Rect(2, 3, 4, 5)
        m = Affine2D.uv_center_map(rect)
        # UV of local texel column 0 / row 0 center is (1/8, 1/10).
        px, py = m.apply((F(1, 8), F(1, 10)))
        self.assertEqual((px, py), (F(2), F(3)))
        # UV corners map to cell boundaries.
        self.assertEqual(m.apply((F(0), F(0))), (F(3, 2), F(5, 2)))
        self.assertEqual(m.apply((F(1), F(1))), (F(11, 2), F(15, 2)))

    def test_rational_coefficients_are_exact(self):
        m = Affine2D.create(a="1/3", b="2/7", e="-1/4",
                             c="0", d="5/11", f="1/2")
        px, py = m.apply((F(1), F(1)))
        self.assertEqual(px, F(1, 3) + F(2, 7) - F(1, 4))
        self.assertEqual(py, F(5, 11) + F(1, 2))
        # No binary float leakage: denominators divide a small lcm.
        self.assertEqual(px.denominator, 84)

    def test_translated_map(self):
        m = Affine2D.uv_center_map(Rect(0, 0, 2, 2))
        moved = m.translated(4, 0)
        self.assertEqual(moved.apply((F(1, 2), F(1, 2))), (F(9, 2), F(1, 2)))


class FootprintTests(unittest.TestCase):
    def test_interior_four_corners_equal_weights(self):
        fp = bilinear_footprint(F(5, 2), F(3, 2))
        self.assertEqual((fp.x0, fp.y0, fp.x1, fp.y1), (2, 1, 3, 2))
        self.assertEqual((fp.fx, fp.fy), (F(1, 2), F(1, 2)))
        self.assertEqual(
            [c.cell for c in fp.corners],
            [(2, 1), (3, 1), (2, 2), (3, 2)],
        )
        self.assertTrue(all(c.weight == F(1, 4) for c in fp.corners))
        self.assertEqual(fp.weight_sum, F(1))
        self.assertEqual(len(fp.read_corners), 4)

    def test_zero_fraction_axis_drops_two_corners(self):
        # px is exactly an integer (a texel center column), py is half-way.
        fp = bilinear_footprint(F(0), F(1, 2))
        read = {c.cell: c.weight for c in fp.read_corners}
        self.assertEqual(set(read), {(0, 0), (0, 1)})
        self.assertEqual(read[(0, 0)], F(1, 2))
        self.assertEqual(read[(0, 1)], F(1, 2))
        zero = [c for c in fp.corners if c.weight == 0]
        self.assertEqual({c.cell for c in zero}, {(1, 0), (1, 1)})

    def test_exact_center_reads_single_texel_with_weight_one(self):
        fp = bilinear_footprint(F(3), F(4))
        self.assertEqual(len(fp.read_corners), 1)
        corner = fp.read_corners[0]
        self.assertEqual((corner.cell, corner.weight), ((3, 4), F(1)))

    def test_weights_always_sum_to_one_for_arbitrary_rationals(self):
        for px, py in ((F(1, 3), F(2, 5)), (F(-7, 2), F(11, 3)),
                       (F(100, 7), F(0))):
            fp = bilinear_footprint(px, py)
            self.assertEqual(fp.weight_sum, F(1))
            self.assertTrue(all(c.weight >= 0 for c in fp.corners))

    def test_trace_is_recomputable_text(self):
        aff = Affine2D.create(4, 0, "-1/2", 0, 2, "-1/2")
        fp = bilinear_footprint(*aff.apply((F(3, 4), F(1, 2))))
        text = "\n".join(fp.trace(coord=(F(3, 4), F(1, 2)), affine=aff))
        self.assertIn("(u, v) = (3/4, 1/2)", text)
        self.assertIn("px = 4*u - 1/2; py = 2*v - 1/2", text)
        self.assertIn("(px, py) = (5/2, 1/2)", text)
        self.assertIn("纹素 (2, 0) 权重 1/4 (读取)", text)


class EdgeResolverTests(unittest.TestCase):
    def test_clamp(self):
        r = Rect(0, 0, 2, 2)
        self.assertEqual(clamp_cell_to_rect((-1, 5), r), (0, 1))
        self.assertEqual(clamp_cell_to_rect((2, 2), r), (1, 1))

    def test_repeat_wraps_negative_and_overshoot(self):
        r = Rect(1, 1, 2, 2)  # cells x,y in {1,2}
        self.assertEqual(repeat_cell_to_rect((-1, -1), r), (1, 1))
        # local x = (3-1) mod 2 = 0 -> global 1; local y = (4-1) mod 2 = 1 -> global 2
        self.assertEqual(repeat_cell_to_rect((3, 4), r), (1, 2))

    def test_mirror_reflects(self):
        r = Rect(0, 0, 3, 3)
        self.assertEqual(mirror_cell_to_rect((-1, 0), r), (1, 0))
        self.assertEqual(mirror_cell_to_rect((3, 0), r), (1, 0))
        self.assertEqual(mirror_cell_to_rect((0, -1), r), (0, 1))
        one = Rect(5, 5, 1, 1)
        self.assertEqual(mirror_cell_to_rect((99, 99), one), (5, 5))


if __name__ == "__main__":
    unittest.main(verbosity=2)
