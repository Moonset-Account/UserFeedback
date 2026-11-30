"""分区剪枝规划测试：精确/宽边界、空洞、跳过解释。"""

import unittest
from datetime import datetime

from flight_scan.model import FoldPolicy, PieceKind
from flight_scan.planner import (
    PartitionKind,
    ScanReason,
    SkipCode,
    explain_skips,
    intervals_overlap,
    plan_scan,
)
from tests.synthdata import (
    H,
    xny_partitions,
    xny_schedule,
    xny_spring_partitions,
)


def ids(partitions):
    return {p.partition_id for p in partitions}


class TestXnyFoldPlanning(unittest.TestCase):
    """查询本地 [01:00, 03:00)，跨 XNY 秋折。"""

    Q0 = datetime(2026, 11, 1, 1, 0)
    Q1 = datetime(2026, 11, 1, 3, 0)

    def setUp(self):
        self.sch = xny_schedule()
        self.parts = xny_partitions()

    def test_both_policy_scans_wide_and_precise_hits(self):
        plan = plan_scan(self.sch, self.Q0, self.Q1, FoldPolicy.BOTH, self.parts)
        scanned = ids(plan.scan_partitions())
        # BOTH -> UTC 连续覆盖 [05:00, 08:00)：p05/p06/p07 三个精确分区
        self.assertEqual(scanned, {"p05", "p06", "p07"})
        reasons = {s.partition.partition_id: s.reason for s in plan.scans}
        self.assertEqual(reasons["p05"], ScanReason.PRECISE_HIT)
        # 宽分区 [09:00,17:00) 与查询完全不相交 -> 可剪枝
        skip = plan.skip_map()
        self.assertIn("p-wide", skip)
        self.assertEqual(skip["p-wide"].code, SkipCode.DISJOINT_WIDE)
        self.assertIn("p-prev-wide", skip)
        self.assertEqual(skip["p-prev-wide"].code, SkipCode.DISJOINT_WIDE)
        # p08=[08:00,09:00) 与查询末端 08:00 相接但不含其行 -> 空洞；更远处 after
        self.assertEqual(skip["p08"].code, SkipCode.IN_HOLE)
        self.assertEqual(skip["p17"].code, SkipCode.AFTER_QUERY)

    def test_first_policy_precise_partition_in_hole_is_skipped(self):
        plan = plan_scan(
            self.sch, self.Q0, self.Q1, FoldPolicy.FIRST, self.parts
        )
        # FIRST -> UTC [05:00,06:00) 与 [07:00,08:00)，[06:00,07:00)=空洞
        scanned = ids(plan.scan_partitions())
        self.assertEqual(scanned, {"p05", "p07"})
        skip = plan.skip_map()
        self.assertEqual(skip["p06"].code, SkipCode.IN_HOLE)
        # 每个跳过分区都有非空解释
        explanations = explain_skips(plan)
        self.assertEqual(len(explanations), len(plan.skipped))
        self.assertTrue(all(len(text) > 20 for text in explanations))
        hole_text = skip["p06"].detail
        self.assertIn("p06", hole_text)
        self.assertIn("空洞", hole_text)

    def test_second_policy_keeps_unique_first_occurrence(self):
        plan = plan_scan(
            self.sch, self.Q0, self.Q1, FoldPolicy.SECOND, self.parts
        )
        # SECOND 保留 fold=1 段，同时 fold=0 段在其 UTC 瞬间本地时刻唯一，
        # 也要保留 -> UTC 连续覆盖 [05:00,08:00)，与 BOTH 的分区集相同
        scanned = ids(plan.scan_partitions())
        self.assertEqual(scanned, {"p05", "p06", "p07"})
        self.assertNotIn("p06", plan.skip_map())
        # 但折返片段仍只标记 SECOND 取向对应的第二次
        fold_kinds = [p.kind for p in plan.pieces if "fold" in p.kind.value]
        self.assertIn(PieceKind.FOLD_SECOND, fold_kinds)

    def test_wide_partition_overlapping_query_must_be_scanned(self):
        """宽边界 [09:00,17:00) 与查询 [08:00,10:00) 局部相交：必须整区扫描。"""
        plan = plan_scan(
            self.sch,
            datetime(2026, 11, 1, 3, 0),
            datetime(2026, 11, 1, 5, 0),  # 本地 -> UTC [08:00,10:00)
            FoldPolicy.BOTH,
            self.parts,
        )
        scanned = ids(plan.scan_partitions())
        self.assertIn("p-wide", scanned)
        reason = {
            s.partition.partition_id: s.reason for s in plan.scans
        }["p-wide"]
        self.assertEqual(reason, ScanReason.WIDE_OVERLAP)
        # 即使宽分区内部 [10:00,17:00) 没有任何查询行，也不能剪枝
        self.assertTrue(all(s.partition.partition_id != "p-wide"
                            for s in plan.skipped))

    def test_every_partition_is_decided_exactly_once(self):
        for policy in FoldPolicy:
            with self.subTest(policy=policy):
                plan = plan_scan(self.sch, self.Q0, self.Q1, policy, self.parts)
                decided = ids(plan.scan_partitions()) | ids(
                    p.partition for p in plan.skipped
                )
                self.assertEqual(decided, ids(self.parts))


class TestWidePartitionFullScanOnGapQuery(unittest.TestCase):
    """查询整体落在春令时缺口：精确分区可跳过，宽分区必须保留。"""

    def test_gap_query_decisions(self):
        sch = xny_schedule()
        parts = xny_spring_partitions()
        plan = plan_scan(
            sch,
            datetime(2026, 3, 8, 2, 0),
            datetime(2026, 3, 8, 3, 0),  # 不存在的本地小时
            FoldPolicy.BOTH,
            parts,
        )
        self.assertEqual(plan.utc_intervals, ())
        scanned = ids(plan.scan_partitions())
        # 宽分区元数据不精确，不能依赖“缺口无行”剪枝
        self.assertEqual(scanned, {"s-wide"})
        reasons = {s.partition.partition_id: s.reason for s in plan.scans}
        self.assertEqual(reasons["s-wide"], ScanReason.WIDE_FULL)
        skip = plan.skip_map()
        # 无有效 UTC 区间：精确分区确定无行，统一归入空洞类原因
        self.assertEqual(skip["s11"].code, SkipCode.IN_HOLE)
        self.assertEqual(skip["s10"].code, SkipCode.IN_HOLE)
        self.assertEqual(skip["s12"].code, SkipCode.IN_HOLE)


class TestOverlapSemantics(unittest.TestCase):
    def test_half_open_touch_is_not_overlap(self):
        d = datetime(2026, 1, 1)
        self.assertFalse(
            intervals_overlap((d, d + H), (d + H, d + 2 * H))
        )
        self.assertTrue(
            intervals_overlap((d, d + 2 * H), (d + H, d + 3 * H))
        )

    def test_invalid_bounds_rejected(self):
        from flight_scan.planner import Bounds

        with self.assertRaises(ValueError):
            Bounds(datetime(2026, 1, 2), datetime(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
