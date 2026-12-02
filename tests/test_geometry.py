"""矩形几何、矩形分解与键计数测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.geometry import (  # noqa: E402
    CONTAINED,
    DISJOINT,
    PARTIAL,
    Rectangle,
    cell_relation,
    count_rectangle_keys,
    decompose_rectangles,
)
from quadkey_planner.morton import cell_at, decode, encode  # noqa: E402


class TestGeometry(unittest.TestCase):
    def test_relations(self):
        bits = 3
        root = cell_at(bits, 0, 0)
        self.assertEqual(cell_relation(bits, root, [Rectangle(0, 0, 8, 8)]),
                         CONTAINED)
        self.assertEqual(cell_relation(bits, root, [Rectangle(8, 8, 9, 9)]),
                         DISJOINT)
        self.assertEqual(cell_relation(bits, root, [Rectangle(0, 0, 3, 3)]),
                         PARTIAL)

    def test_rectangle_key_count_matches_brute(self):
        bits = 3
        rects = [Rectangle(1, 2, 6, 5), Rectangle(4, 0, 7, 7)]
        root = cell_at(bits, 0, 0)
        count = count_rectangle_keys(bits, root, rects)
        # 暴力统计
        n = 1 << bits
        expected = 0
        for x in range(n):
            for y in range(n):
                if any(r.contains_point(x, y) for r in rects):
                    expected += 1
        self.assertEqual(count, expected)

    def test_decomposition_partitions_rectangle(self):
        bits = 4
        rects = [Rectangle(1, 3, 11, 9)]
        cells = decompose_rectangles(bits, rects)
        # 互不重叠
        for i, a in enumerate(cells):
            for b in cells[i + 1:]:
                self.assertTrue(a.hi < b.lo or b.hi < a.lo)
        # 覆盖的坐标点集合与矩形一致
        covered = set()
        for cell in cells:
            for key in range(cell.lo, cell.hi + 1):
                covered.add(key)
        expected = set()
        for x in range(1 << bits):
            for y in range(1 << bits):
                if any(r.contains_point(x, y) for r in rects):
                    expected.add(encode(x, y))
        self.assertEqual(covered, expected)

    def test_union_of_rectangles(self):
        bits = 3
        rects = [Rectangle(0, 0, 2, 2), Rectangle(6, 6, 8, 8)]
        cells = decompose_rectangles(bits, rects)
        covered = set()
        for cell in cells:
            covered.update(range(cell.lo, cell.hi + 1))
        expected = {encode(x, y) for x in range(8) for y in range(8)
                    if (x < 2 and y < 2) or (x >= 6 and y >= 6)}
        self.assertEqual(covered, expected)

    def test_empty_rectangle(self):
        self.assertEqual(decompose_rectangles(3, [Rectangle(2, 2, 2, 2)]), ())

    def test_invalid_rectangle(self):
        with self.assertRaises(ValueError):
            Rectangle(3, 0, 1, 2)
        with self.assertRaises(ValueError):
            Rectangle(0, 5, 2, 1)


if __name__ == "__main__":
    unittest.main()
