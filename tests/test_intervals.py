"""半开区间工具的单元测试。"""

import unittest

from destruction_audit.intervals import (
    intersect,
    intersect_all,
    merge,
    normalize,
    subtract,
)


class TestIntervalUtils(unittest.TestCase):
    def test_normalize_sorts_and_rejects_bad_ranges(self):
        self.assertEqual(normalize([(5, 8), (0, 2)]), [(0, 2), (5, 8)])
        with self.assertRaises(ValueError):
            normalize([(3, 3)])
        with self.assertRaises(ValueError):
            normalize([(-1, 2)])
        with self.assertRaises(ValueError):
            normalize([(4, 2)])
        with self.assertRaises(TypeError):
            normalize([(1.0, 2)])

    def test_merge_overlapping_and_adjacent(self):
        self.assertEqual(merge([(0, 3), (2, 5), (8, 9), (5, 8)]), [(0, 9)])
        self.assertEqual(merge([(0, 2), (3, 5)]), [(0, 2), (3, 5)])
        self.assertEqual(merge([]), [])

    def test_intersect_and_intersect_all(self):
        self.assertEqual(intersect((0, 5), (3, 8)), (3, 5))
        self.assertIsNone(intersect((0, 5), (5, 8)))  # 半开边界相接不算相交
        self.assertEqual(
            intersect_all([(0, 4), (6, 10)], (2, 8)),
            [(2, 4), (6, 8)],
        )

    def test_subtract_holes_and_edges(self):
        self.assertEqual(subtract((0, 10), [(2, 4), (7, 8)]),
                         [(0, 2), (4, 7), (8, 10)])
        self.assertEqual(subtract((0, 5), [(0, 5)]), [])
        self.assertEqual(subtract((0, 5), []), [(0, 5)])
        # 覆盖超出窗口时不产生负区间
        self.assertEqual(subtract((2, 4), [(0, 10)]), [])


if __name__ == "__main__":
    unittest.main()
