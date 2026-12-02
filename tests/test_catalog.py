"""快照目录、区间合并与物理页记账测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quadkey_planner.catalog import (  # noqa: E402
    Segment,
    build_catalog,
    merge_intervals,
    overlap_length,
    pages_touched,
)


class TestCatalog(unittest.TestCase):
    def test_merge_intervals(self):
        self.assertEqual(merge_intervals([]), [])
        self.assertEqual(
            merge_intervals([(5, 9), (1, 3), (4, 4), (20, 21)]),
            [(1, 9), (20, 21)],
        )
        # 相邻整数区间 [1,2] 与 [3,4] 合并
        self.assertEqual(merge_intervals([(1, 2), (3, 4)]), [(1, 4)])

    def test_overlap_length(self):
        self.assertEqual(overlap_length(1, 5, 4, 8), 2)
        self.assertEqual(overlap_length(1, 3, 4, 8), 0)
        self.assertEqual(overlap_length(1, 10, 2, 2), 1)

    def test_same_page_merged_once_max_fee(self):
        segs = [
            Segment(0, 10, page=7, read_cost=10),
            Segment(100, 110, page=7, read_cost=6),
            Segment(50, 60, page=2, read_cost=3),
        ]
        cat = build_catalog(segs)
        # 同页取最大费用，只保留一个物理页号
        self.assertEqual(cat.page_fee[7], 10)
        self.assertEqual(cat.page_fee[2], 3)
        self.assertEqual(cat.page_count, 2)

    def test_pages_touched(self):
        segs = [
            Segment(0, 10, page=7, read_cost=10),
            Segment(100, 110, page=7, read_cost=6),
            Segment(50, 60, page=2, read_cost=3),
        ]
        cat = build_catalog(segs)
        self.assertEqual(pages_touched(cat, 0, 200), [2, 7])
        self.assertEqual(pages_touched(cat, 0, 9), [7])
        self.assertEqual(pages_touched(cat, 30, 49), [])

    def test_too_many_pages_rejected(self):
        segs = [Segment(i * 100, i * 100 + 1, page=i, read_cost=1)
                for i in range(13)]
        with self.assertRaises(ValueError):
            build_catalog(segs)
        # 13 个段但都在同一页，仍然合法
        same_page = [Segment(i * 100, i * 100 + 1, page=0, read_cost=1)
                     for i in range(13)]
        self.assertEqual(build_catalog(same_page).page_count, 1)

    def test_invalid_segment(self):
        with self.assertRaises(ValueError):
            Segment(5, 4, 0, 1)
        with self.assertRaises(ValueError):
            Segment(0, 4, 0, -1)


if __name__ == "__main__":
    unittest.main()
