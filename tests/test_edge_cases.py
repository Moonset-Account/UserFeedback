"""边界与交错：单表视图、重复基表行、多请求交错、三表连接、复合主键、空表。"""

import unittest

from viewupdater import (
    BaseTable,
    DeleteRequest,
    DeletableRow,
    JoinCondition,
    ProjectionColumn,
    build_witnesses,
    plan_view_deletion,
    recompute_view,
)


class SingleTableTest(unittest.TestCase):
    def test_single_table_projection_with_duplicate_rows(self):
        # 无连接条件、单表；重复行通过不同主键区分。
        t = BaseTable(
            "T",
            [
                {"id": 1, "v": "x"},
                {"id": 2, "v": "x"},
                {"id": 3, "v": "y"},
            ],
            ("id",),
        )
        plan = plan_view_deletion(
            [t], (),
            [ProjectionColumn("T", "v", "v")],
            [DeleteRequest(("x",), 1)],
            [DeletableRow("T", (1,), 2), DeletableRow("T", (2,), 1)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 1.0)
        self.assertEqual([d.key for d in plan.deletions], [(2,)])
        bag = recompute_view([t], (), [ProjectionColumn("T", "v", "v")],
                             {"T": {(2,)}})
        self.assertEqual(bag, {("x",): 1, ("y",): 1})

    def test_single_table_no_deletable_rows_is_infeasible(self):
        t = BaseTable("T", [{"id": 1, "v": "x"}], ("id",))
        plan = plan_view_deletion(
            [t], (),
            [ProjectionColumn("T", "v", "v")],
            [DeleteRequest(("x",), 1)],
            [],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        self.assertIn("uncoverable_witness", plan.infeasibility.reason_codes)


class InterleavingTest(unittest.TestCase):
    def test_same_base_row_in_multiple_different_projected_values(self):
        # t1(b1) 被 (a1,b1) 与 (a2,b1) 两个不同投影值的见证共享。
        r = BaseTable(
            "R", [{"k1": "r1", "a": "a1"}, {"k1": "r2", "a": "a2"}], ("k1",)
        )
        sx = BaseTable(
            "S",
            [
                {"k2": "s1", "a": "a1", "b": "b1"},
                {"k2": "s2", "a": "a2", "b": "b1"},
            ],
            ("k2",),
        )
        t = BaseTable("T", [{"k3": "t1", "b": "b1"}], ("k3",))
        joins = [
            JoinCondition("R", "a", "S", "a"),
            JoinCondition("S", "b", "T", "b"),
        ]
        projections = [
            ProjectionColumn("R", "a", "ra"),
            ProjectionColumn("T", "b", "tb"),
        ]
        # 同时请求两个值各消 1 份：唯一可删行 t1 一次摧毁两个见证，
        # 恰好同时满足两个请求 => 可行，总代价 3。
        plan = plan_view_deletion(
            [r, sx, t], joins, projections,
            [
                DeleteRequest(("a1", "b1"), 1),
                DeleteRequest(("a2", "b1"), 1),
            ],
            [DeletableRow("T", ("t1",), 3)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 3.0)
        self.assertEqual(plan.deletions[0].witnesses_destroyed, (0, 1))
        # 也可以删 s1+s2（代价 1+1）时更便宜：验证优化器选便宜方案。
        plan2 = plan_view_deletion(
            [r, sx, t], joins, projections,
            [
                DeleteRequest(("a1", "b1"), 1),
                DeleteRequest(("a2", "b1"), 1),
            ],
            [
                DeletableRow("T", ("t1",), 3),
                DeletableRow("S", ("s1",), 1),
                DeletableRow("S", ("s2",), 1),
            ],
        )
        self.assertTrue(plan2.feasible)
        self.assertEqual(plan2.total_cost, 2.0)
        self.assertEqual(
            sorted((d.table, d.key) for d in plan2.deletions),
            [("S", ("s1",)), ("S", ("s2",))],
        )

    def test_multiple_requests_exact_multiplicity_preserved(self):
        r = BaseTable("R", [{"k1": 1, "a": 1}, {"k1": 2, "a": 2}], ("k1",))
        s = BaseTable(
            "S",
            [
                {"k2": 10, "b": 1},
                {"k2": 11, "b": 1},
                {"k2": 12, "b": 2},
                {"k2": 13, "b": 2},
            ],
            ("k2",),
        )
        joins = [JoinCondition("R", "a", "S", "b")]
        projections = [
            ProjectionColumn("R", "a", "a"),
            ProjectionColumn("S", "b", "b"),
        ]
        # (1,1) 重数 2，(2,2) 重数 2。各消 1 份，未请求部分保持原样。
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 1), DeleteRequest((2, 2), 1)],
            [
                DeletableRow("S", (10,), 1),
                DeletableRow("S", (12,), 1),
                DeletableRow("R", (1,), 10),
            ],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(
            sorted((d.table, d.key) for d in plan.deletions),
            [("S", (10,)), ("S", (12,))],
        )
        rows = {row.value: row for row in plan.recomputed}
        self.assertEqual(rows[(1, 1)].new_multiplicity, 1)
        self.assertEqual(rows[(2, 2)].new_multiplicity, 1)

    def test_composite_primary_key(self):
        t = BaseTable(
            "T",
            [
                {"org": "o1", "seq": 1, "v": "x"},
                {"org": "o1", "seq": 2, "v": "x"},
                {"org": "o2", "seq": 1, "v": "y"},
            ],
            ("org", "seq"),
        )
        plan = plan_view_deletion(
            [t], (),
            [ProjectionColumn("T", "v", "v")],
            [DeleteRequest(("x",), 1)],
            [
                DeletableRow("T", ("o1", 1), 5),
                DeletableRow("T", ("o1", 2), 2),
            ],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.deletions[0].key, ("o1", 2))

    def test_empty_base_table_produces_no_witnesses(self):
        r = BaseTable("R", [], ("k1",))
        s = BaseTable("S", [{"k2": 1, "b": 1}], ("k2",))
        joins = [JoinCondition("R", "a", "S", "b")]
        projections = [ProjectionColumn("S", "b", "b")]
        witnesses = build_witnesses([r, s], joins, projections)
        self.assertEqual(witnesses, ())
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1,), 1)],
            [DeletableRow("S", (1,), 1)],
        )
        self.assertFalse(plan.feasible)
        assert plan.infeasibility is not None
        self.assertIn("missing_requested_value", plan.infeasibility.reason_codes)

    def test_duplicate_base_rows_distinct_primary_keys(self):
        # 完全相同内容的两行（除主键）产生两个见证。
        t = BaseTable(
            "T",
            [{"id": 1, "v": "x"}, {"id": 2, "v": "x"}],
            ("id",),
        )
        plan = plan_view_deletion(
            [t], (),
            [ProjectionColumn("T", "v", "v")],
            [DeleteRequest(("x",), 2)],
            [DeletableRow("T", (1,), 1), DeletableRow("T", (2,), 1)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.deletions), 2)
        rows = {row.value: row for row in plan.recomputed}
        self.assertEqual(rows[("x",)].new_multiplicity, 0)

    def test_deletable_row_not_in_any_witness_is_ignored_by_optimizer(self):
        r = BaseTable("R", [{"k1": 1, "a": 1}, {"k1": 9, "a": 9}], ("k1",))
        s = BaseTable("S", [{"k2": 10, "b": 1}], ("k2",))
        joins = [JoinCondition("R", "a", "S", "b")]
        projections = [ProjectionColumn("R", "a", "a")]
        # r9 不参与任何见证；正代价时优化器不会选它。
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1,), 1)],
            [DeletableRow("R", (1,), 4), DeletableRow("R", (9,), 1)],
        )
        self.assertTrue(plan.feasible)
        self.assertEqual([d.key for d in plan.deletions], [(1,)])

    def test_overlapping_witness_destroyed_once_not_double_counted(self):
        # 回归：同一见证由两个被删行共同支撑时，并集语义下只摧毁一次。
        # R: r1(a1)；S: s1(b1)；连接 (a=b)，投影 (R.a, S.b)，
        # 只有一个见证 w0 = r1-s1，r1 与 s1 都可删。
        # 请求消去 1 份 => 任一单行方案即可；若错误地按行累加，
        # 双删会被记成摧毁 2 份，且单行方案的代价比较也会失真。
        r = BaseTable("R", [{"k1": "r1", "a": 1}], ("k1",))
        s = BaseTable("S", [{"k2": "s1", "b": 1}], ("k2",))
        joins = [JoinCondition("R", "a", "S", "b")]
        projections = [
            ProjectionColumn("R", "a", "ra"),
            ProjectionColumn("S", "b", "sb"),
        ]
        plan = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 1)],
            [
                DeletableRow("R", ("r1",), 2),
                DeletableRow("S", ("s1",), 3),
            ],
        )
        self.assertTrue(plan.feasible)
        # 最便宜的精确方案是单行 r1（代价 2），双删代价 5 且无额外收益。
        self.assertEqual(plan.total_cost, 2.0)
        self.assertEqual(len(plan.deletions), 1)
        rows = {row.value: row for row in plan.recomputed}
        self.assertEqual(rows[(1, 1)].old_multiplicity, 1)
        self.assertEqual(rows[(1, 1)].new_multiplicity, 0)

        # 请求消去 2 份但只有 1 个见证 => 无解，且最近尝试不得出现负重数。
        plan2 = plan_view_deletion(
            [r, s], joins, projections,
            [DeleteRequest((1, 1), 2)],
            [
                DeletableRow("R", ("r1",), 2),
                DeletableRow("S", ("s1",), 3),
            ],
        )
        self.assertFalse(plan2.feasible)
        closest = plan2.infeasibility.closest_attempt
        for row in closest.differences:
            self.assertGreaterEqual(row.new_multiplicity, 0)
        self.assertEqual(closest.remaining_deficit, 1)
        self.assertEqual(closest.side_effects, 0)

    def test_sixteen_deletable_rows_limit_boundary(self):
        t = BaseTable(
            "T",
            [{"id": i, "v": "x"} for i in range(16)],
            ("id",),
        )
        deletable = [DeletableRow("T", (i,), 1) for i in range(16)]
        plan = plan_view_deletion(
            [t], (),
            [ProjectionColumn("T", "v", "v")],
            [DeleteRequest(("x",), 16)],
            deletable,
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(len(plan.deletions), 16)
        self.assertEqual(plan.total_cost, 16.0)

    def test_over_limit_rejected(self):
        t = BaseTable(
            "T",
            [{"id": i, "v": "x"} for i in range(17)],
            ("id",),
        )
        with self.assertRaises(ValueError):
            plan_view_deletion(
                [t], (),
                [ProjectionColumn("T", "v", "v")],
                [DeleteRequest(("x",), 1)],
                [DeletableRow("T", (i,), 1) for i in range(17)],
            )


class ValidationTest(unittest.TestCase):
    def test_duplicate_primary_key_rejected(self):
        with self.assertRaises(ValueError):
            BaseTable("T", [{"id": 1}, {"id": 1}], ("id",))

    def test_negative_cost_rejected(self):
        with self.assertRaises(ValueError):
            DeletableRow("T", (1,), -0.01)

    def test_non_positive_elimination_rejected(self):
        with self.assertRaises(ValueError):
            DeleteRequest((1,), 0)

    def test_unknown_table_reference_rejected(self):
        t = BaseTable("T", [{"id": 1, "v": "x"}], ("id",))
        with self.assertRaises(ValueError):
            plan_view_deletion(
                [t], (),
                [ProjectionColumn("T", "v", "v")],
                [DeleteRequest(("x",), 1)],
                [DeletableRow("Other", (1,), 1)],
            )

    def test_disconnected_join_graph_rejected(self):
        r = BaseTable("R", [{"k1": 1, "a": 1}], ("k1",))
        s = BaseTable("S", [{"k2": 1, "b": 1}], ("k2",))
        u = BaseTable("U", [{"k3": 1, "c": 1}], ("k3",))
        with self.assertRaises(ValueError):
            plan_view_deletion(
                [r, s, u],
                [JoinCondition("R", "a", "S", "b")],
                [ProjectionColumn("R", "a", "a")],
                [DeleteRequest((1,), 1)],
                [],
            )

    def test_duplicate_request_on_same_value_rejected(self):
        t = BaseTable("T", [{"id": 1, "v": "x"}], ("id",))
        with self.assertRaises(ValueError):
            plan_view_deletion(
                [t], (),
                [ProjectionColumn("T", "v", "v")],
                [DeleteRequest(("x",), 1), DeleteRequest(("x",), 1)],
                [],
            )

    def test_deletable_row_missing_from_table_rejected(self):
        t = BaseTable("T", [{"id": 1, "v": "x"}], ("id",))
        with self.assertRaises(ValueError):
            plan_view_deletion(
                [t], (),
                [ProjectionColumn("T", "v", "v")],
                [DeleteRequest(("x",), 1)],
                [DeletableRow("T", (99,), 1)],
            )


if __name__ == "__main__":
    unittest.main()
