"""Rect 几何：半开坐标、面积、交集、裁剪（越界按零处理）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest

from tileconv.geometry import EMPTY, Rect, clip_rect, intersect, union_bounds


class TestRect(unittest.TestCase):
    def test_basic_dims_and_area(self):
        rect = Rect(1, 2, 5, 6)
        self.assertEqual((rect.height, rect.width), (4, 4))
        self.assertEqual(rect.area, 16)
        self.assertFalse(rect.is_empty)
        self.assertTrue(rect)

    def test_empty_rects(self):
        for rect in (Rect(3, 0, 3, 5), Rect(0, 4, 2, 4), Rect(0, 0, 0, 0)):
            self.assertTrue(rect.is_empty)
            self.assertEqual(rect.area, 0)
            self.assertFalse(rect)
        self.assertEqual(EMPTY.area, 0)

    def test_intersect_cases(self):
        a = Rect(0, 0, 4, 4)
        self.assertEqual(intersect(a, Rect(2, 3, 6, 7)), Rect(2, 3, 4, 4))
        self.assertEqual(intersect(a, Rect(4, 0, 6, 4)), EMPTY)
        self.assertEqual(intersect(a, Rect(1, 1, 2, 2)), Rect(1, 1, 2, 2))

    def test_clip_drops_out_of_grid_padding_zeros(self):
        # 推回矩形越出 5x5 网格，裁掉的部分对应按需提供的零。
        rect = Rect(-2, -3, 6, 7)
        clipped = clip_rect(rect, 5, 5)
        self.assertEqual(clipped, Rect(0, 0, 5, 5))
        self.assertEqual(clipped.area, 25)

    def test_clip_fully_outside_is_empty(self):
        clipped = clip_rect(Rect(9, 9, 12, 12), 5, 5)
        self.assertEqual(clipped, EMPTY)

    def test_union_bounds(self):
        bounds = union_bounds([Rect(0, 0, 1, 2), Rect(3, 4, 5, 6)])
        self.assertEqual(bounds, Rect(0, 0, 5, 6))
        self.assertEqual(union_bounds([]), EMPTY)
        self.assertEqual(union_bounds([EMPTY, Rect(1, 1, 2, 2)]), Rect(1, 1, 2, 2))


if __name__ == "__main__":
    unittest.main()
