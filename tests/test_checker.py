"""check_equivalence 的搜索次序、最小反例选择与边界报告测试。"""

import time
import unittest

from bagquery import (
    Distinct,
    Project,
    QueryDomain,
    Scan,
    TableSpec,
    check_equivalence,
    find_counterexample,
)


class TestMinimalCounterexampleOrdering(unittest.TestCase):
    def test_picks_min_total_then_lex_smallest_vector(self):
        # 单表两个候选，cap 均为 2。
        # q1 是列 0 的袋投影；q2 是其去重。
        # 只要某个候选重数 >=2 就有差异；总行数最小为 2 的反例向量有
        # (0,2) 与 (2,0)，按候选顺序字典序最小者是 (0,2)（第二个候选重复）。
        domain = QueryDomain((
            TableSpec("T", ("v",), ((1,), (2,)), (2, 2)),
        ))
        q1 = Project(Scan("T"), (0,))
        q2 = Distinct(Project(Scan("T"), (0,)))

        report = check_equivalence(domain, q1, q2)
        self.assertFalse(report.equivalent)
        ce = report.counterexample
        self.assertIsNotNone(ce)
        self.assertEqual(ce.vector, (0, 2))
        self.assertEqual(ce.total_base_rows, 2)
        self.assertEqual(ce.vector_label, "(T#0=0, T#1=2)")
        diff = {entry.row: entry for entry in ce.diff}
        self.assertEqual(diff[(2,)].q1_count, 2)
        self.assertEqual(diff[(2,)].q2_count, 1)
        # 第一个候选的值在该向量下未出现，不出现在差异中
        self.assertNotIn((1,), diff)
        # find_counterexample 便捷包装返回同一反例
        self.assertEqual(find_counterexample(domain, q1, q2).vector, (0, 2))

    def test_total_layer_priority_with_uneven_caps(self):
        # caps=(3,1)：第二个候选上限只有 1，不可能在总行数 2 的层里
        # 以 (0,2) 成为反例。总行数 1 的两个向量 (0,1)/(1,0) 两侧一致；
        # 总行数 2 层内次序为 (1,1)（一致）-> (2,0)（第一候选重复两份，
        # 袋投影重数 2 vs 去重 1），故最小反例是 (2,0)。
        domain = QueryDomain((
            TableSpec("T", ("v",), ((7,), (8,)), (3, 1)),
        ))
        q1 = Project(Scan("T"), (0,))
        q2 = Distinct(Project(Scan("T"), (0,)))
        ce = find_counterexample(domain, q1, q2)
        self.assertEqual(ce.vector, (2, 0))
        self.assertEqual(ce.total_base_rows, 2)
        self.assertEqual(
            {e.row: (e.q1_count, e.q2_count) for e in ce.diff},
            {(7,): (2, 1)},
        )

    def test_shared_domain_instance_used_for_both_trees(self):
        # 两棵树都引用 L；检查器为每个向量只建一个实例并分别求值，
        # 这里通过“自连接 + 袋投影”的可预测结果确认引用共享同一袋。
        domain = QueryDomain((
            TableSpec("L", ("k", "a"), ((1, "x"),), (2,)),
            TableSpec("R", ("k", "b"), ((1, "y"),), (1,)),
        ))
        from bagquery import EquiJoin

        self_join = EquiJoin(Scan("L"), Scan("L"), ((0, 0),))
        q1 = Project(self_join, (1, 3))  # L.a(下标1) 与 第二个 L.a(下标3)
        q2 = Project(Scan("L"), (1,))  # 形状不同（1 列），必然不等价
        report = check_equivalence(domain, q1, q2)
        self.assertFalse(report.equivalent)
        # 最小差异向量：(0,0) 两侧皆空且 q1 元数不同但袋皆空 -> 袋相等；
        # (0,1)/(1,0) 中 q1 自连接至少需要 L 非空：向量 (1,0) 时
        # q1 = ('x','x')×1，q2 = ('x',)×1，行数元组长度不同 -> 差异。
        self.assertEqual(report.counterexample.vector, (1, 0))


class TestEquivalentReportAndBoundary(unittest.TestCase):
    def test_equivalent_projection_composition_reports_full_boundary(self):
        domain = QueryDomain((
            TableSpec(
                "L", ("k", "a"), ((1, "x"), (2, "y")), (2, 1),
                nullable=frozenset({"a"}),
            ),
            TableSpec("R", ("k", "b"), ((1, "p"),), (1,)),
        ))
        # 投影复合恒等：Project(Project(T, [0,1]), [0]) == Project(T, [0])
        q1 = Project(Project(Scan("L"), (0, 1)), (0,))
        q2 = Project(Scan("L"), (0,))
        report = check_equivalence(domain, q1, q2)
        self.assertTrue(report.equivalent)
        self.assertIsNone(report.counterexample)

        boundary = report.boundary
        # 槽位：L 两候选 caps 2,1；R 一候选 cap1 -> 3 槽
        self.assertEqual(boundary.slot_labels, ("L#0", "L#1", "R#0"))
        self.assertEqual(boundary.raw_vector_count, 3 * 2 * 2)  # (2+1)(1+1)(1+1)
        self.assertEqual(boundary.valid_vector_count, boundary.raw_vector_count)
        self.assertEqual(boundary.constraint_filtered_count, 0)
        self.assertEqual(boundary.evaluated_vector_count, boundary.raw_vector_count)

        text = report.describe()
        self.assertIn("完整检查输入边界", text)
        self.assertIn("L#0", text)
        self.assertIn("Π(cap_i+1): 12", text)
        self.assertIn("约定输入范围内等价", text)
        # JSON 报告可序列化且结构完整
        payload = report.to_dict()
        self.assertTrue(payload["equivalent"])
        self.assertIsNone(payload["counterexample"])
        self.assertEqual(payload["boundary"]["raw_vector_count"], 12)

    def test_constraints_shrink_checked_boundary_and_can_restore_equivalence(self):
        # 与 TestMinimal... 相同的查询对，但 T.v 上有非空唯一约束：
        # 任何候选重数 >=2 都非法；两个候选键不同，互相不撞键。
        domain = QueryDomain((
            TableSpec(
                "T", ("v",), ((1,), (2,)), (2, 2),
                unique_keys=(("v",),),
            ),
        ))
        q1 = Project(Scan("T"), (0,))
        q2 = Distinct(Project(Scan("T"), (0,)))
        report = check_equivalence(domain, q1, q2)
        self.assertTrue(report.equivalent, msg=report.describe())
        b = report.boundary
        self.assertEqual(b.raw_vector_count, 9)
        self.assertEqual(b.valid_vector_count, 4)  # 每候选只能 0/1 份
        self.assertEqual(b.constraint_filtered_count, 5)
        self.assertEqual(b.evaluated_vector_count, 4)
        self.assertIn("因唯一约束被排除的向量: 5", report.describe())

    def test_disabling_constraints_finds_the_duplicate_witness(self):
        domain = QueryDomain((
            TableSpec(
                "T", ("v",), ((1,), (2,)), (2, 2),
                unique_keys=(("v",),),
            ),
        ))
        q1 = Project(Scan("T"), (0,))
        q2 = Distinct(Project(Scan("T"), (0,)))
        report = check_equivalence(domain, q1, q2, enforce_constraints=False)
        self.assertFalse(report.equivalent)
        self.assertEqual(report.counterexample.vector, (0, 2))
        self.assertEqual(report.boundary.constraint_filtered_count, 0)
        self.assertEqual(report.boundary.valid_vector_count, 9)

    def test_max_scale_three_tables_four_candidates_each(self):
        # 题面上限规模：3 表 × 4 候选，cap 全 1 -> 2^12 = 4096 向量。
        tables = []
        for t in range(3):
            tables.append(
                TableSpec(
                    name=f"T{t}",
                    columns=("v",),
                    candidates=tuple((10 * t + i,) for i in range(4)),
                    caps=(1, 1, 1, 1),
                )
            )
        domain = QueryDomain(tuple(tables))
        self.assertEqual(len(domain.slots), 12)
        self.assertEqual(domain.raw_vector_count(), 4096)

        q1 = Project(Scan("T0"), (0,))
        q2 = Project(Project(Scan("T0"), (0,)), (0,))
        start = time.perf_counter()
        report = check_equivalence(domain, q1, q2)
        elapsed = time.perf_counter() - start
        self.assertTrue(report.equivalent)
        self.assertEqual(report.boundary.evaluated_vector_count, 4096)
        # 仅记录性能证据，不做严格时序断言（共享 CI 可能抖动）。
        print(f"\n[max-scale] 4096 vectors checked in {elapsed:.3f}s")
        self.assertLess(elapsed, 30.0)


class TestShapeValidation(unittest.TestCase):
    def test_bad_column_index_raises(self):
        domain = QueryDomain((TableSpec("T", ("a", "b"), ((1, 2),), (1,)),))
        with self.assertRaises(Exception):
            check_equivalence(domain, Project(Scan("T"), (5,)), Scan("T"))

    def test_unknown_table_raises(self):
        domain = QueryDomain((TableSpec("T", ("a",), ((1,),), (1,)),))
        with self.assertRaises(Exception):
            check_equivalence(domain, Scan("Ghost"), Scan("T"))


if __name__ == "__main__":
    unittest.main()
