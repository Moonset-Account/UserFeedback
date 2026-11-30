"""端到端复核：规划行集合 == 逐条 UTC->本地反查的参照行集合。

覆盖：
* 两个跨夏令时折返的机场（XNY、XLN）；
* FIRST / SECOND / BOTH 三种重复时刻选择；
* 部分分区只提供宽边界（包络相交必须整区扫描）；
* 春令时缺口查询（无任何本地记录）；
* 半开边界行的归属。
"""

import unittest
from datetime import datetime

from flight_scan.model import FoldPolicy, PieceKind
from flight_scan.planner import (
    ScanReason,
    SkipCode,
    plan_scan,
)
from flight_scan.verify import (
    FlightRow,
    assign_row_to_partition,
    plan_row_ids,
    reconcile,
    reference_row_ids,
)
from tests.synthdata import (
    ALL_POLICIES,
    xln_partitions,
    xln_rows,
    xln_schedule,
    xny_partitions,
    xny_rows,
    xny_schedule,
    xny_spring_partitions,
)


class TestXnyReconcile(unittest.TestCase):
    """XNY 秋折：本地 [01:00, 03:00) 查询，含重复小时。"""

    Q0 = datetime(2026, 11, 1, 1, 0)
    Q1 = datetime(2026, 11, 1, 3, 0)

    def setUp(self):
        self.sch = xny_schedule()
        self.rows = xny_rows()
        self.parts = xny_partitions()

    def test_plan_matches_reference_for_every_policy(self):
        for policy in ALL_POLICIES:
            with self.subTest(policy=policy):
                plan = plan_scan(
                    self.sch, self.Q0, self.Q1, policy, self.parts
                )
                report = reconcile(
                    self.rows,
                    self.sch,
                    self.Q0,
                    self.Q1,
                    policy,
                    plan,
                    self.parts,
                )
                self.assertTrue(
                    report.matched,
                    msg=(
                        f"policy={policy} 漏取={set(report.missing_ids)} "
                        f"多取={set(report.extra_ids)}"
                    ),
                )
                # 参照集合本身非空，证明断言确实在比较真实数据
                self.assertGreater(len(report.reference_ids), 0)

    def test_policy_relationship_on_repeated_rows(self):
        """策略只在重复时刻的第二次（fold=1）行上产生差异。

        * 普通行与 fold=0 第一次（其 UTC 瞬间本地时刻唯一）：三种策略都含；
        * fold=1 第二次行：FIRST 排除，SECOND/BOTH 包含；
        * BOTH == FIRST ∪ SECOND，且规划路径与逐条反查完全一致。
        """
        plans = {
            p: plan_scan(self.sch, self.Q0, self.Q1, p, self.parts)
            for p in ALL_POLICIES
        }
        refs = {
            p: reference_row_ids(self.rows, self.sch, self.Q0, self.Q1, p)
            for p in ALL_POLICIES
        }
        # 所有 fold=1 第二次行：FIRST 不含、SECOND 含
        second_rows = {
            r.row_id
            for r in self.rows
            if self.sch.is_ambiguous_utc(r.utc_time)
        }
        self.assertTrue(second_rows)  # 夹具里确实存在折返窗口内的行
        self.assertTrue(second_rows.isdisjoint(refs[FoldPolicy.FIRST]))
        self.assertTrue(second_rows.issubset(refs[FoldPolicy.SECOND]))
        # FIRST 是 SECOND 的真子集，差异恰好是 fold=1 行
        self.assertTrue(refs[FoldPolicy.FIRST] < refs[FoldPolicy.SECOND])
        self.assertEqual(
            refs[FoldPolicy.SECOND] - refs[FoldPolicy.FIRST], second_rows
        )
        # BOTH 与 SECOND 行集合相同（都覆盖两次出现）
        self.assertEqual(refs[FoldPolicy.BOTH], refs[FoldPolicy.SECOND])
        self.assertEqual(
            refs[FoldPolicy.BOTH],
            refs[FoldPolicy.FIRST] | refs[FoldPolicy.SECOND],
        )
        # 规划路径复现同样的集合关系
        planned = {
            p: plan_row_ids(self.rows, plans[p], self.parts) for p in ALL_POLICIES
        }
        for p in ALL_POLICIES:
            self.assertEqual(planned[p], refs[p])
        self.assertEqual(
            planned[FoldPolicy.FIRST] | planned[FoldPolicy.SECOND],
            planned[FoldPolicy.BOTH],
        )

    def test_fold_rows_carried_by_piece_markers(self):
        """BOTH 规划必须保留两个折返片段及其 fold 标记。"""
        plan = plan_scan(
            self.sch, self.Q0, self.Q1, FoldPolicy.BOTH, self.parts
        )
        folds = [p for p in plan.pieces if p.kind in (
            PieceKind.FOLD_FIRST, PieceKind.FOLD_SECOND
        )]
        self.assertEqual([p.fold for p in folds], [0, 1])

    def test_wide_partition_scan_filters_out_rows_outside_intervals(self):
        """宽分区整区扫描，但区间外的行必须被 UTC 区间过滤掉。"""
        # 本地 [03:00,05:00) -> UTC [08:00,10:00)；宽分区 [09:00,17:00)
        q0, q1 = datetime(2026, 11, 1, 3, 0), datetime(2026, 11, 1, 5, 0)
        plan = plan_scan(self.sch, q0, q1, FoldPolicy.BOTH, self.parts)
        reasons = {s.partition.partition_id: s.reason for s in plan.scans}
        self.assertEqual(reasons["p-wide"], ScanReason.WIDE_OVERLAP)
        report = reconcile(
            self.rows, self.sch, q0, q1, FoldPolicy.BOTH, plan, self.parts
        )
        self.assertTrue(report.matched)
        planned = plan_row_ids(self.rows, plan, self.parts)
        # 宽分区里 [10:00,17:00) 的行即便被扫描也不会进入结果
        for row in self.rows:
            owner = assign_row_to_partition(row, self.parts)
            if owner is not None and owner.partition_id == "p-wide":
                if row.utc_time >= datetime(2026, 11, 1, 10, 0):
                    self.assertNotIn(row.row_id, planned)
                else:
                    self.assertIn(row.row_id, planned)

    def test_skipped_partitions_explained(self):
        plan = plan_scan(
            self.sch, self.Q0, self.Q1, FoldPolicy.FIRST, self.parts
        )
        codes = {s.partition.partition_id: s.code for s in plan.skipped}
        # 空洞分区、相接分区、不相交宽分区各有明确原因
        self.assertEqual(codes["p06"], SkipCode.IN_HOLE)
        # p08=[08:00,09:00) 与查询末端 08:00 相接但不持有查询行 -> 空洞类
        self.assertEqual(codes["p08"], SkipCode.IN_HOLE)
        self.assertEqual(codes["p-wide"], SkipCode.DISJOINT_WIDE)
        self.assertEqual(codes["p-prev-wide"], SkipCode.DISJOINT_WIDE)
        for skipped in plan.skipped:
            self.assertTrue(skipped.detail.strip())
            self.assertIn(skipped.partition.partition_id, skipped.detail)


class TestXlnReconcile(unittest.TestCase):
    """XLN 秋折：本地查询跨 UTC 日界，分区含宽边界。"""

    Q0 = datetime(2026, 10, 25, 0, 30)
    Q1 = datetime(2026, 10, 25, 3, 30)

    def setUp(self):
        self.sch = xln_schedule()
        self.rows = xln_rows()
        self.parts = xln_partitions()

    def test_plan_matches_reference_for_every_policy(self):
        for policy in ALL_POLICIES:
            with self.subTest(policy=policy):
                plan = plan_scan(
                    self.sch, self.Q0, self.Q1, policy, self.parts
                )
                report = reconcile(
                    self.rows,
                    self.sch,
                    self.Q0,
                    self.Q1,
                    policy,
                    plan,
                    self.parts,
                )
                self.assertTrue(
                    report.matched,
                    msg=(
                        f"policy={policy} 漏取={set(report.missing_ids)} "
                        f"多取={set(report.extra_ids)}"
                    ),
                )

    def test_wide_partition_kept_and_precise_hole_skipped(self):
        # FIRST 策略下 UTC 出现 [01:00,02:00) 空洞
        plan = plan_scan(
            self.sch, self.Q0, self.Q1, FoldPolicy.FIRST, self.parts
        )
        scanned = {s.partition.partition_id for s in plan.scans}
        # 宽分区 [00:00,04:00) 包络相交 -> 必须扫描（空洞也在其包络内）
        self.assertIn("l-wide", scanned)
        reasons = {s.partition.partition_id: s.reason for s in plan.scans}
        self.assertEqual(reasons["l-wide"], ScanReason.WIDE_OVERLAP)
        # 前一天宽分区完全不相交，仍可保守剪枝
        skip = {s.partition.partition_id: s.code for s in plan.skipped}
        self.assertEqual(skip["l-prev-wide"], SkipCode.DISJOINT_WIDE)
        self.assertEqual(skip["l04"], SkipCode.AFTER_QUERY)


class TestGapQueryReconcile(unittest.TestCase):
    """春令时缺口查询：没有任何本地记录，参照集合为空，规划同样为空。"""

    def test_gap_returns_empty_row_set(self):
        sch = xny_schedule()
        parts = xny_spring_partitions()
        rows = [
            # 缺口前后的 UTC 行，反查本地都不在 [02:00,03:00) 内
            FlightRow("g1", datetime(2026, 3, 8, 6, 30)),
            FlightRow("g2", datetime(2026, 3, 8, 7, 30)),
        ]
        q0, q1 = datetime(2026, 3, 8, 2, 0), datetime(2026, 3, 8, 3, 0)
        plan = plan_scan(sch, q0, q1, FoldPolicy.BOTH, parts)
        report = reconcile(rows, sch, q0, q1, FoldPolicy.BOTH, plan, parts)
        self.assertEqual(set(report.reference_ids), set())
        self.assertTrue(report.matched)
        # 宽分区仍被保留扫描，精确分区被跳过
        self.assertIn("s-wide", report.scanned_partition_ids)
        self.assertIn("s11", report.skipped_partition_ids)


class TestHalfOpenBoundaryRows(unittest.TestCase):
    def test_left_boundary_included_right_excluded(self):
        sch = xny_schedule()
        parts = xny_partitions()
        # 本地 [00:00,01:00) -> UTC [04:00,05:00)
        rows = [
            FlightRow("at-left", datetime(2026, 11, 1, 4, 0)),
            FlightRow("at-right", datetime(2026, 11, 1, 5, 0)),
        ]
        q0, q1 = datetime(2026, 11, 1, 0, 0), datetime(2026, 11, 1, 1, 0)
        plan = plan_scan(sch, q0, q1, FoldPolicy.BOTH, parts)
        planned = plan_row_ids(rows, plan, parts)
        reference = reference_row_ids(rows, sch, q0, q1, FoldPolicy.BOTH)
        self.assertEqual(planned, reference)
        self.assertEqual(planned, {"at-left"})


if __name__ == "__main__":
    unittest.main()
