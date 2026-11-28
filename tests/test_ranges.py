"""字段区间工具的单元测试：合并、补集、边界与非法输入。"""

from __future__ import annotations

import unittest

from handover_acceptance.ranges import (
    complement_ranges,
    merge_ranges,
    normalize_ranges,
    ranges_equal,
    to_json_ranges,
)


class MergeRangesTest(unittest.TestCase):
    def test_merge_disjoint_and_overlapping(self) -> None:
        self.assertEqual(
            merge_ranges([[1, 3], [2, 5], [8, 10], [10, 12]]),
            [(1, 5), (8, 12)],
        )

    def test_merge_drops_empty_and_sorts(self) -> None:
        self.assertEqual(
            merge_ranges([[7, 7], [4, 6], [1, 2]]),
            [(1, 2), (4, 6)],
        )

    def test_merge_empty_input(self) -> None:
        self.assertEqual(merge_ranges([]), [])

    def test_merge_adjacent_touching_endpoints(self) -> None:
        # [1,4) 与 [4,7) 端点相接，合并为一个区间
        self.assertEqual(merge_ranges([[1, 4], [4, 7]]), [(1, 7)])

    def test_normalize_rejects_negative_and_inverted(self) -> None:
        with self.assertRaises(ValueError):
            normalize_ranges([[-1, 3]])
        with self.assertRaises(ValueError):
            normalize_ranges([[5, 2]])
        with self.assertRaises(ValueError):
            normalize_ranges([[1, "3"]])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            normalize_ranges([[1, True]])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            normalize_ranges([[1]])  # type: ignore[list-item]


class ComplementRangesTest(unittest.TestCase):
    def test_complement_basic(self) -> None:
        # 总字段 1..10，内部 [4,7) -> 公开 [1,4) 与 [7,11)
        self.assertEqual(
            complement_ranges([[4, 7]], 10),
            [(1, 4), (7, 11)],
        )

    def test_complement_all_internal(self) -> None:
        # 整页都是内部字段时公开范围为空
        self.assertEqual(complement_ranges([[1, 7]], 6), [])

    def test_complement_none_internal_returns_full_page(self) -> None:
        self.assertEqual(complement_ranges([], 6), [(1, 7)])

    def test_complement_boundaries(self) -> None:
        # 内部字段恰好覆盖首尾
        self.assertEqual(
            complement_ranges([[1, 2], [6, 7]], 6),
            [(2, 6)],
        )

    def test_complement_rejects_out_of_bounds(self) -> None:
        with self.assertRaises(ValueError):
            complement_ranges([[9, 12]], 10)
        with self.assertRaises(ValueError):
            complement_ranges([[1, 4]], -1)

    def test_complement_merges_input_first(self) -> None:
        # 相交的内部区间先合并再求补集
        self.assertEqual(
            complement_ranges([[3, 6], [5, 8]], 10),
            [(1, 3), (8, 11)],
        )


class EqualityAndJsonTest(unittest.TestCase):
    def test_ranges_equal_after_normalization(self) -> None:
        self.assertTrue(ranges_equal([[1, 4], [4, 7]], [[1, 7]]))
        self.assertFalse(ranges_equal([[1, 4]], [[1, 5]]))

    def test_to_json_ranges_returns_lists(self) -> None:
        rendered = to_json_ranges([(1, 3), (3, 5)])
        self.assertEqual(rendered, [[1, 5]])
        for pair in rendered:
            self.assertIsInstance(pair, list)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
