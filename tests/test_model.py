"""OffsetSchedule 的本地/UTC 双向换算与区间映射测试。"""

import unittest
from datetime import datetime, timedelta

from flight_scan.model import (
    AmbiguousLocalTime,
    FoldPolicy,
    NonexistentLocalTime,
    PieceKind,
    merge_intervals,
)
from tests.synthdata import H, xny_schedule, xln_schedule


class TestXnyFoldConversions(unittest.TestCase):
    """XNY 秋折：本地 01:00-03:00，UTC 05:00-08:00。"""

    def setUp(self):
        self.sch = xny_schedule()

    def test_utc_to_local_around_fold(self):
        sch = self.sch
        # 夏令时 UTC-4
        self.assertEqual(
            sch.utc_to_local(datetime(2026, 11, 1, 5, 59)),
            datetime(2026, 11, 1, 1, 59),
        )
        # 折返窗口内：同一个本地 01:30 出现两次
        self.assertEqual(
            sch.utc_to_local(datetime(2026, 11, 1, 5, 30)),
            datetime(2026, 11, 1, 1, 30),
        )
        self.assertEqual(
            sch.utc_to_local(datetime(2026, 11, 1, 6, 30)),
            datetime(2026, 11, 1, 1, 30),
        )
        # 窗口结束后回到冬令时 UTC-5
        self.assertEqual(
            sch.utc_to_local(datetime(2026, 11, 1, 7, 0)),
            datetime(2026, 11, 1, 2, 0),
        )
        self.assertEqual(
            sch.utc_to_local(datetime(2026, 11, 1, 8, 0)),
            datetime(2026, 11, 1, 3, 0),
        )

    def test_ambiguity_flag(self):
        sch = self.sch
        self.assertFalse(sch.is_ambiguous_utc(datetime(2026, 11, 1, 5, 59)))
        # [06:00, 07:00) 是 fold=1 的第二次
        self.assertTrue(sch.is_ambiguous_utc(datetime(2026, 11, 1, 6, 0)))
        self.assertTrue(sch.is_ambiguous_utc(datetime(2026, 11, 1, 6, 59)))
        self.assertFalse(sch.is_ambiguous_utc(datetime(2026, 11, 1, 7, 0)))

    def test_local_to_utc_fold_needs_choice(self):
        sch = self.sch
        wall = datetime(2026, 11, 1, 1, 30)
        with self.assertRaises(AmbiguousLocalTime):
            sch.local_to_utc(wall)
        self.assertEqual(
            sch.local_to_utc(wall, fold=0),
            datetime(2026, 11, 1, 5, 30),
        )
        self.assertEqual(
            sch.local_to_utc(wall, fold=1),
            datetime(2026, 11, 1, 6, 30),
        )

    def test_local_to_utc_normal(self):
        sch = self.sch
        self.assertEqual(
            sch.local_to_utc(datetime(2026, 11, 1, 0, 0)),
            datetime(2026, 11, 1, 4, 0),
        )
        self.assertEqual(
            sch.local_to_utc(datetime(2026, 11, 1, 3, 0)),
            datetime(2026, 11, 1, 8, 0),
        )

    def test_round_trip_dense_sweep(self):
        """逐分钟扫过折返前后 6 小时：本地(+fold) 与 UTC 双向自洽。"""
        sch = self.sch
        t = datetime(2026, 11, 1, 3, 0)
        end = datetime(2026, 11, 1, 10, 0)
        while t < end:
            wall = sch.utc_to_local(t)
            window = sch._window_at(wall)
            if window is not None and window.transition.is_fold:
                # 重复挂钟时刻：按该 UTC 瞬间处于第几次显式给 fold
                fold = 1 if sch.is_ambiguous_utc(t) else 0
                back = sch.local_to_utc(wall, fold=fold)
            else:
                back = sch.local_to_utc(wall)
            self.assertEqual(back, t)
            t += timedelta(minutes=1)

    def test_map_interval_both_policy(self):
        sch = self.sch
        pieces = sch.map_interval(
            datetime(2026, 11, 1, 1, 0),
            datetime(2026, 11, 1, 3, 0),
            FoldPolicy.BOTH,
        )
        kinds = [p.kind for p in pieces]
        # 查询起点 01:00 恰为折返窗口起点，故无前置 NORMAL：
        # 折返两段 + 窗口后的普通段
        self.assertEqual(
            kinds,
            [
                PieceKind.FOLD_FIRST,
                PieceKind.FOLD_SECOND,
                PieceKind.NORMAL,
            ],
        )
        first, second = pieces[0], pieces[1]
        self.assertEqual(first.fold, 0)
        self.assertEqual(second.fold, 1)
        # 同一段本地 [01:00,02:00) 的两段 UTC
        self.assertEqual(
            (first.utc_start, first.utc_end),
            (datetime(2026, 11, 1, 5, 0), datetime(2026, 11, 1, 6, 0)),
        )
        self.assertEqual(
            (second.utc_start, second.utc_end),
            (datetime(2026, 11, 1, 6, 0), datetime(2026, 11, 1, 7, 0)),
        )
        # BOTH：三段半开区间首尾相接（相接不合并），连续覆盖 [05:00,08:00)
        self.assertEqual(
            sch.merged_utc_intervals(
                datetime(2026, 11, 1, 1, 0),
                datetime(2026, 11, 1, 3, 0),
                FoldPolicy.BOTH,
            ),
            [
                (datetime(2026, 11, 1, 5, 0), datetime(2026, 11, 1, 6, 0)),
                (datetime(2026, 11, 1, 6, 0), datetime(2026, 11, 1, 7, 0)),
                (datetime(2026, 11, 1, 7, 0), datetime(2026, 11, 1, 8, 0)),
            ],
        )

    def test_map_interval_first_second_policies(self):
        sch = self.sch
        q0, q1 = datetime(2026, 11, 1, 1, 0), datetime(2026, 11, 1, 3, 0)
        first_intervals = sch.merged_utc_intervals(q0, q1, FoldPolicy.FIRST)
        second_intervals = sch.merged_utc_intervals(q0, q1, FoldPolicy.SECOND)
        # FIRST 只取第一次：[05:00,06:00) 与普通段 [07:00,08:00)，
        # 中间 [06:00,07:00)（fold=1 第二次）成为空洞
        self.assertEqual(
            first_intervals,
            [
                (datetime(2026, 11, 1, 5, 0), datetime(2026, 11, 1, 6, 0)),
                (datetime(2026, 11, 1, 7, 0), datetime(2026, 11, 1, 8, 0)),
            ],
        )
        # SECOND 保留 fold=0 唯一出现段 + fold=1 第二次段 + 普通段，
        # 三段相接，连续覆盖 [05:00,08:00)
        self.assertEqual(
            second_intervals,
            [
                (datetime(2026, 11, 1, 5, 0), datetime(2026, 11, 1, 6, 0)),
                (datetime(2026, 11, 1, 6, 0), datetime(2026, 11, 1, 7, 0)),
                (datetime(2026, 11, 1, 7, 0), datetime(2026, 11, 1, 8, 0)),
            ],
        )
        # SECOND 与 BOTH 的 UTC 覆盖相同，但折返片段标记不同
        second_pieces = sch.map_interval(q0, q1, FoldPolicy.SECOND)
        both_pieces = sch.map_interval(q0, q1, FoldPolicy.BOTH)
        self.assertEqual(
            [p.kind for p in second_pieces],
            [PieceKind.FOLD_FIRST, PieceKind.FOLD_SECOND, PieceKind.NORMAL],
        )
        self.assertEqual(
            [p.kind for p in both_pieces],
            [PieceKind.FOLD_FIRST, PieceKind.FOLD_SECOND, PieceKind.NORMAL],
        )

    def test_half_open_boundaries(self):
        """半开语义：查询终点本地时刻不纳入。"""
        sch = self.sch
        pieces = sch.map_interval(
            datetime(2026, 11, 1, 0, 0),
            datetime(2026, 11, 1, 0, 0),
            FoldPolicy.BOTH,
        )
        self.assertEqual(pieces, [])
        intervals = sch.merged_utc_intervals(
            datetime(2026, 11, 1, 0, 0),
            datetime(2026, 11, 1, 1, 0),
            FoldPolicy.BOTH,
        )
        self.assertEqual(
            intervals,
            [(datetime(2026, 11, 1, 4, 0), datetime(2026, 11, 1, 5, 0))],
        )


class TestXnySpringGap(unittest.TestCase):
    """XNY 春跳：本地 02:00-03:00 不存在。"""

    def setUp(self):
        self.sch = xny_schedule()

    def test_nonexistent_wall_time(self):
        sch = self.sch
        with self.assertRaises(NonexistentLocalTime):
            sch.local_to_utc(datetime(2026, 3, 8, 2, 30))
        # 缺口边界之外可正常换算
        self.assertEqual(
            sch.local_to_utc(datetime(2026, 3, 8, 1, 59)),
            datetime(2026, 3, 8, 6, 59),
        )
        self.assertEqual(
            sch.local_to_utc(datetime(2026, 3, 8, 3, 0)),
            datetime(2026, 3, 8, 7, 0),
        )

    def test_gap_piece_is_empty_utc(self):
        sch = self.sch
        pieces = sch.map_interval(
            datetime(2026, 3, 8, 1, 0),
            datetime(2026, 3, 8, 4, 0),
            FoldPolicy.BOTH,
        )
        gap = [p for p in pieces if p.kind is PieceKind.GAP]
        self.assertEqual(len(gap), 1)
        self.assertTrue(gap[0].is_empty_utc)
        self.assertEqual(gap[0].local_start, datetime(2026, 3, 8, 2, 0))
        self.assertEqual(gap[0].local_end, datetime(2026, 3, 8, 3, 0))
        # 非空片段只剩缺口前后两段
        non_empty = [p for p in pieces if not p.is_empty_utc]
        self.assertEqual(
            [(p.utc_start, p.utc_end) for p in non_empty],
            [
                (datetime(2026, 3, 8, 6, 0), datetime(2026, 3, 8, 7, 0)),
                (datetime(2026, 3, 8, 7, 0), datetime(2026, 3, 8, 8, 0)),
            ],
        )

    def test_query_fully_inside_gap_has_no_interval(self):
        sch = self.sch
        intervals = sch.merged_utc_intervals(
            datetime(2026, 3, 8, 2, 0),
            datetime(2026, 3, 8, 3, 0),
            FoldPolicy.BOTH,
        )
        self.assertEqual(intervals, [])


class TestXlnFold(unittest.TestCase):
    """XLN 秋折：本地 01:00-02:00 重复，UTC [01:00,02:00) 为第二次。"""

    def setUp(self):
        self.sch = xln_schedule()

    def test_fold_conversions(self):
        sch = self.sch
        self.assertEqual(
            sch.local_to_utc(datetime(2026, 10, 25, 1, 30), fold=0),
            datetime(2026, 10, 25, 0, 30),
        )
        self.assertEqual(
            sch.local_to_utc(datetime(2026, 10, 25, 1, 30), fold=1),
            datetime(2026, 10, 25, 1, 30),
        )
        self.assertTrue(sch.is_ambiguous_utc(datetime(2026, 10, 25, 1, 0)))
        self.assertFalse(sch.is_ambiguous_utc(datetime(2026, 10, 25, 2, 0)))

    def test_cross_utc_midnight_query(self):
        sch = self.sch
        # 本地 [00:00, 03:00)，BOTH -> 四段半开区间相接，
        # 连续覆盖 UTC [前一天 23:00, 当天 03:00)
        intervals = sch.merged_utc_intervals(
            datetime(2026, 10, 25, 0, 0),
            datetime(2026, 10, 25, 3, 0),
            FoldPolicy.BOTH,
        )
        self.assertEqual(
            intervals,
            [
                (
                    datetime(2026, 10, 24, 23, 0),
                    datetime(2026, 10, 25, 0, 0),
                ),
                (
                    datetime(2026, 10, 25, 0, 0),
                    datetime(2026, 10, 25, 1, 0),
                ),
                (
                    datetime(2026, 10, 25, 1, 0),
                    datetime(2026, 10, 25, 2, 0),
                ),
                (
                    datetime(2026, 10, 25, 2, 0),
                    datetime(2026, 10, 25, 3, 0),
                ),
            ],
        )
        # FIRST 排除 fold=1 段 [01:00,02:00)，留下一个空洞；
        # 前段 NORMAL 与 FOLD_FIRST 在 24:00 相接，半开相接不合并，故为三段
        first_only = sch.merged_utc_intervals(
            datetime(2026, 10, 25, 0, 0),
            datetime(2026, 10, 25, 3, 0),
            FoldPolicy.FIRST,
        )
        self.assertEqual(
            first_only,
            [
                (
                    datetime(2026, 10, 24, 23, 0),
                    datetime(2026, 10, 25, 0, 0),
                ),
                (
                    datetime(2026, 10, 25, 0, 0),
                    datetime(2026, 10, 25, 1, 0),
                ),
                (
                    datetime(2026, 10, 25, 2, 0),
                    datetime(2026, 10, 25, 3, 0),
                ),
            ],
        )
        # 折返窗口起点本地 01:00，单点换算验证两次出现
        wall = datetime(2026, 10, 25, 1, 30)
        self.assertEqual(
            sch.local_to_utc(wall, fold=0),
            datetime(2026, 10, 25, 0, 30),
        )
        self.assertEqual(
            sch.local_to_utc(wall, fold=1),
            datetime(2026, 10, 25, 1, 30),
        )


class TestMergeIntervals(unittest.TestCase):
    def test_merge_overlapping_and_keep_touching_apart(self):
        d = datetime(2026, 1, 1)
        iv = lambda a, b: (d + a * H, d + b * H)  # noqa: E731
        # 真正重叠（[1,3) 与 [2,4)）才合并；相接的 [4,5) 保持独立
        self.assertEqual(
            merge_intervals([iv(3, 4), iv(1, 3), iv(2, 4), iv(4, 5)]),
            [iv(1, 4), iv(4, 5)],
        )

    def test_disjoint_and_empty(self):
        d = datetime(2026, 1, 1)
        iv = lambda a, b: (d + a * H, d + b * H)  # noqa: E731
        self.assertEqual(
            merge_intervals([iv(1, 2), iv(3, 4)]),
            [iv(1, 2), iv(3, 4)],
        )
        self.assertEqual(merge_intervals([]), [])


if __name__ == "__main__":
    unittest.main()
