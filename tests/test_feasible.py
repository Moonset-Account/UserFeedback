"""正常场景：可行性、最小代价、字典序决胜、重算对照与独立交叉核对。"""

import unittest

from viewupdater import (
    BaseTable,
    DeletePlan,
    DeleteRequest,
    DeletableRow,
    JoinCondition,
    ProjectionColumn,
    plan_view_deletion,
    recompute_view,
)


def two_table_problem():
    """R(k1,a) ⋈(a=b) S(k2,b)，投影 (a, b)。

    见证：
      w0: r1(1) -- s1(1)   -> (1,1)
      w1: r1(1) -- s2(1)   -> (1,1)
      w2: r2(2) -- s3(2)   -> (2,2)
    r1 参与两个相同投影值的见证；r2 只参与 (2,2)。
    """
    r = BaseTable(
        "R",
        [{"k1": 1, "a": 1}, {"k1": 2, "a": 2}],
        ("k1",),
    )
    s = BaseTable(
        "S",
        [
            {"k2": 10, "b": 1},
            {"k2": 11, "b": 1},
            {"k2": 12, "b": 2},
        ],
        ("k2",),
    )
    joins = [JoinCondition("R", "a", "S", "b")]
    projections = [
        ProjectionColumn("R", "a", "a"),
        ProjectionColumn("S", "b", "b"),
    ]
    return r, s, joins, projections


class FeasibleScenarioTest(unittest.TestCase):
    def test_witness_count_and_multiplicity(self):
        r, s, joins, projections = two_table_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 1)],
            [DeletableRow("R", (1,), 5), DeletableRow("S", (10,), 1)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.witnesses), 3)
        rows = {row.value: row for row in plan.recomputed}
        self.assertEqual(rows[(1, 1)].old_multiplicity, 2)
        self.assertEqual(rows[(1, 1)].new_multiplicity, 1)
        self.assertEqual(rows[(1, 1)].status, "requested")
        self.assertEqual(rows[(2, 2)].new_multiplicity, 1)
        self.assertEqual(rows[(2, 2)].status, "ok")

    def test_minimum_cost_wins_over_expensive_shared_row(self):
        # 消去 2 份 (1,1)：删 r1（代价 5，一次摧毁两个见证）
        # 或删 s1+s2（代价 1+1=2）。选便宜的组合。
        r, s, joins, projections = two_table_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 2)],
            [
                DeletableRow("R", (1,), 5),
                DeletableRow("S", (10,), 1),
                DeletableRow("S", (11,), 1),
                DeletableRow("S", (12,), 3),
            ],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 2.0)
        self.assertEqual(
            [(d.table, d.key) for d in plan.deletions],
            [("S", (10,)), ("S", (11,))],
        )
        # 每条删除项都记录被摧毁的见证。
        destroyed = sorted(w for d in plan.deletions for w in d.witnesses_destroyed)
        self.assertEqual(destroyed, [0, 1])

    def test_lexicographic_tie_break_single_rows(self):
        # 构造两个各自只摧毁一个见证的等代价单行方案。
        # R(k1,a): r1->1, r2->1；S(k2,b): s1->1
        # 见证：r1-s1 ->(1), r2-s1 ->(1)，各可由 r1 或 r2 单独精确消去。
        r = BaseTable("R", [{"k1": 1, "a": 1}, {"k1": 2, "a": 1}], ("k1",))
        s = BaseTable("S", [{"k2": 10, "b": 1}], ("k2",))
        joins = [JoinCondition("R", "a", "S", "b")]
        projections = [ProjectionColumn("R", "a", "a")]
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1,), 1)],
            [DeletableRow("R", (2,), 4), DeletableRow("R", (1,), 4)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 4.0)
        # 输入次序故意颠倒，仍按全局限定主键字典序选 (1,)。
        self.assertEqual([(d.table, d.key) for d in plan.deletions], [("R", (1,))])

    def test_lexicographic_tie_break_across_tables(self):
        # 跨表等代价决胜。对称两表：
        # R2(ra,a=1),(rb,a=1) ⋈ S2(sa,b=1),(sb,b=1)，投影只取 R2.a。
        # 四个见证投影值都是 (1,)；每个可删行恰好摧毁两个见证。
        # 请求消去 2 份时，{R2.ra} 与 {S2.sa} 是等代价、等规模的单行方案，
        # 按被删主键序列字典序：表名 R2 < S2，选 R2 的行。
        r2t = BaseTable(
            "R2",
            [{"k1": "ra", "a": 1}, {"k1": "rb", "a": 1}],
            ("k1",),
        )
        s2t = BaseTable(
            "S2",
            [{"k2": "sa", "b": 1}, {"k2": "sb", "b": 1}],
            ("k2",),
        )
        joins2 = [JoinCondition("R2", "a", "S2", "b")]
        proj2 = [ProjectionColumn("R2", "a", "v")]
        plan = plan_view_deletion(
            [r2t, s2t], joins2, proj2,
            [DeleteRequest((1,), 2)],
            [
                DeletableRow("S2", ("sa",), 3),
                DeletableRow("R2", ("ra",), 3),
            ],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 3.0)
        self.assertEqual(
            [(d.table, d.key) for d in plan.deletions], [("R2", ("ra",))]
        )

    def test_lexicographic_tie_break_equal_sets_same_size(self):
        # 两个等代价、等规模方案：{r1} 与 {s10}；字典序选 {r1}。
        r, s, joins, projections = two_table_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 2)],
            [
                DeletableRow("R", (1,), 2),
                DeletableRow("S", (10,), 1),
                DeletableRow("S", (11,), 1),
            ],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 2.0)
        self.assertEqual([(d.table, d.key) for d in plan.deletions], [("R", (1,))])

    def test_cross_check_with_independent_recompute(self):
        # 用独立的完整重算函数核对删除后的包，而不是只信位掩码增量。
        r, s, joins, projections = two_table_problem()
        deletable = [
            DeletableRow("R", (1,), 5),
            DeletableRow("S", (10,), 1),
            DeletableRow("S", (11,), 1),
        ]
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 2)],
            deletable,
        )
        self.assertTrue(plan.feasible)
        deleted: dict[str, set[tuple]] = {}
        for item in plan.deletions:
            deleted.setdefault(item.table, set()).add(item.key)
        bag = recompute_view([r, s], joins, projections, deleted)
        # 独立重算的包只含重数 > 0 的投影值。
        self.assertEqual(bag, {(2, 2): 1})
        # 重算对照中的新重数必须与独立重算逐值一致（消失的值新重数为 0）。
        for row in plan.recomputed:
            self.assertEqual(row.new_multiplicity, bag.get(row.value, 0))

    def test_zero_cost_deletions_allowed(self):
        r, s, joins, projections = two_table_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((2, 2), 1)],
            [DeletableRow("S", (12,), 0)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 0.0)
        self.assertEqual(plan.deletions[0].table, "S")

    def test_request_satisfied_without_deleting_unrelated_rows(self):
        # 只请求消去 (2,2)：不得顺手删掉参与 (1,1) 见证的行。
        r, s, joins, projections = two_table_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((2, 2), 1)],
            [
                DeletableRow("R", (2,), 7),
                DeletableRow("S", (12,), 2),
                DeletableRow("R", (1,), 1),
            ],
        )
        self.assertTrue(plan.feasible)
        # 最便宜的精确方案是删 s12（2）；删 r1 虽然便宜但有副作用，不可行。
        self.assertEqual(plan.total_cost, 2.0)
        self.assertEqual([(d.table, d.key) for d in plan.deletions], [("S", (12,))])

    def test_result_is_frozen_and_serializable(self):
        r, s, joins, projections = two_table_problem()
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 1)],
            [DeletableRow("S", (10,), 1)],
        )
        self.assertIsInstance(plan, DeletePlan)
        payload = plan.to_dict()
        self.assertTrue(payload["feasible"])
        self.assertEqual(payload["deletions"][0]["table"], "S")
        with self.assertRaises(Exception):
            plan.feasible = False  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
