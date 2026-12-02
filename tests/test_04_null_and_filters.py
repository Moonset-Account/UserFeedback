"""NULL 联接规则、逐列空值相等声明与双侧过滤条件测试。"""

import dataclasses
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cardjoin import (  # noqa: E402
    Column,
    JoinRequest,
    JoinSpec,
    Marginal,
    Predicate,
    TableStats,
    analyze_join,
    build_null_demo_request,
)
import fixtures  # noqa: E402
import oracle  # noqa: E402


class TestNullJoinSemantics(unittest.TestCase):
    def test_ordinary_equijoin_skips_null_keys(self):
        result = analyze_join(build_null_demo_request((False, False, False)))
        self.assertEqual((result.min_rows, result.max_rows), (1, 1))
        # 唯一匹配来自非空行 (1,'b',2)
        keys = [g.key for g in result.maximum.groups]
        self.assertEqual(keys, [(1, "b", 2)])

    def test_declared_null_equal_matches_null_bucket(self):
        result = analyze_join(build_null_demo_request((True, True, True)))
        self.assertEqual((result.min_rows, result.max_rows), (2, 2))
        keys = [g.key for g in result.maximum.groups]
        self.assertIn((1, "a", None), keys)
        self.assertIn((1, "b", 2), keys)
        null_group = next(g for g in result.maximum.groups if g.key == (1, "a", None))
        self.assertEqual((null_group.left_count, null_group.right_count,
                         null_group.result_count), (1, 1, 1))

    def test_per_column_declaration_is_coordinate_wise(self):
        # 只有第三列允许 NULL 相等；演示数据里 NULL 恰好都在第三列
        req = build_null_demo_request((False, False, True))
        result = analyze_join(req)
        self.assertEqual(result.max_rows, 2)

    def test_null_vs_non_null_never_matches_even_when_null_equal(self):
        cols = (
            Column("j1", ("A",)),
            Column("j2", ("x",)),
            Column("j3", ("p",)),
        )
        left_null = TableStats(
            name="Lnull", total_rows=1, columns=cols,
            allowed_rows=(("A", None, "p"),),
        )
        right_nonnull = TableStats(
            name="Rval", total_rows=1, columns=cols,
            allowed_rows=(("A", "x", "p"),),
        )
        # 第二列声明 NULL 可相等，但一侧 NULL 一侧非 NULL 仍不匹配
        req = JoinRequest(
            left_null, right_nonnull,
            JoinSpec(("j1", "j2", "j3"), ("j1", "j2", "j3"),
                     (False, True, False)),
        )
        result = analyze_join(req)
        self.assertEqual((result.min_rows, result.max_rows), (0, 0))
        self.assertEqual(result.maximum.groups, ())

        # 两侧都为 NULL 且该列声明可相等 -> 匹配 1 行
        right_null = TableStats(
            name="Rnull", total_rows=1, columns=cols,
            allowed_rows=(("A", None, "p"),),
        )
        req2 = JoinRequest(
            left_null, right_null,
            JoinSpec(("j1", "j2", "j3"), ("j1", "j2", "j3"),
                     (False, True, False)),
        )
        result2 = analyze_join(req2)
        self.assertEqual((result2.min_rows, result2.max_rows), (1, 1))

        # 同样两侧 NULL 但未声明 -> 普通规则跳过 -> 0
        req3 = JoinRequest(
            left_null, right_null,
            JoinSpec(("j1", "j2", "j3"), ("j1", "j2", "j3"),
                     (False, False, False)),
        )
        self.assertEqual(analyze_join(req3).max_rows, 0)


class TestBilateralFilters(unittest.TestCase):
    def _forced_filter_tables(self):
        cols_l = (
            Column("a", ("A", "B")), Column("b", ("x", "y")),
            Column("c", ("p", "q")), Column("grp", ("W", "E")),
        )
        left = TableStats(
            name="fL", total_rows=4, columns=cols_l,
            allowed_rows=(
                ("A", "x", "p", "W"),  # L0 K0
                ("A", "x", "q", "W"),  # L1 K1
                ("B", "y", "p", "E"),  # L2 K2
                ("A", "x", "p", "E"),  # L3 K0（同键不同过滤列）
            ),
            marginals=(
                Marginal(
                    ("b", "c"), ("x", "q"), 1),
                Marginal(
                    ("b", "c"), ("y", "p"), 1),
                Marginal(
                    ("b", "c"), ("x", "p"), 2),
                Marginal(
                    ("grp",), ("W",), 2),
            ),
        )
        cols_r = (
            Column("a", ("A", "B")), Column("b", ("x", "y")),
            Column("c", ("p", "q")), Column("grp", ("W", "E")),
        )
        right = TableStats(
            name="fR", total_rows=4, columns=cols_r,
            allowed_rows=(
                ("A", "x", "p", "W"),  # R0 K0
                ("A", "x", "p", "E"),  # R1 K0
                ("A", "x", "q", "W"),  # R2 K1
                ("B", "y", "p", "E"),  # R3 K2
            ),
            marginals=(
                Marginal(
                    ("b", "c"), ("x", "q"), 1),
                Marginal(
                    ("b", "c"), ("y", "p"), 1),
                Marginal(
                    ("b", "c"), ("x", "p"), 2),
                Marginal(
                    ("grp",), ("W",), 2),
            ),
        )
        return left, right

    def test_no_filters_full_join_is_six(self):
        left, right = self._forced_filter_tables()
        req = JoinRequest(
            left, right, JoinSpec(("a", "b", "c"), ("a", "b", "c"))
        )
        result = analyze_join(req)
        self.assertEqual((result.min_rows, result.max_rows), (6, 6))
        direct = oracle.nested_loop_join_count(
            result.minimum.left_sample.row_dicts(),
            result.minimum.right_sample.row_dicts(),
            ("a", "b", "c"), ("a", "b", "c"), (False, False, False),
        )
        self.assertEqual(direct, 6)

    def test_both_side_filters_keep_only_w_rows(self):
        left, right = self._forced_filter_tables()
        req = JoinRequest(
            left, right, JoinSpec(("a", "b", "c"), ("a", "b", "c")),
            left_filters=(Predicate("grp", "eq", "W"),),
            right_filters=(Predicate("grp", "in", ("W",)),),
        )
        result = analyze_join(req)
        # 过滤后两侧都只剩 K0 各 1 行、K1 各 1 行 -> 1+1=2
        self.assertEqual((result.min_rows, result.max_rows), (2, 2))
        # 样表仍是完整 4 行实例（被过滤掉的 E 行以重数保留在样表中）
        self.assertEqual(len(result.minimum.left_sample.expanded_rows()), 4)
        left_grps = {row["grp"] for row in result.minimum.left_sample.row_dicts()}
        self.assertEqual(left_grps, {"W", "E"})

    def test_one_side_filter_changes_cardinality(self):
        left, right = self._forced_filter_tables()
        req = JoinRequest(
            left, right, JoinSpec(("a", "b", "c"), ("a", "b", "c")),
            left_filters=(Predicate("grp", "is_not_null"),),  # 非空恒真，无影响
        )
        result = analyze_join(req)
        self.assertEqual(result.max_rows, 6)

        req_w = JoinRequest(
            left, right, JoinSpec(("a", "b", "c"), ("a", "b", "c")),
            left_filters=(Predicate("grp", "eq", "W"),),
        )
        result_w = analyze_join(req_w)
        # 左过滤后 K0=1,K1=1；右全量 K0=2,K1=1,K2=1 -> 2+1=3
        self.assertEqual((result_w.min_rows, result_w.max_rows), (3, 3))


class TestInterleavingScenario(unittest.TestCase):
    def test_interleaved_filters_zero_null_flag_matches_oracle(self):
        req = fixtures.filter_interleaving_request()
        result = analyze_join(req)
        # 手工推导：过滤 + 第三列 NULL 相等后只剩两个键组各 2x2=4 -> 8
        self.assertEqual((result.min_rows, result.max_rows), (8, 8))
        verdict = oracle.oracle_analyze(req)
        self.assertTrue(verdict["left_feasible"], verdict)
        self.assertTrue(verdict["right_feasible"], verdict)
        self.assertEqual(verdict["min"], 8)
        self.assertEqual(verdict["max"], 8)
        for endpoint in (result.minimum, result.maximum):
            direct = oracle.endpoint_nested_join_count(req, endpoint)
            self.assertEqual(direct, 8)

    def test_same_scenario_without_null_equality_drops_null_groups(self):
        req = fixtures.filter_interleaving_request()
        ordinary = dataclasses.replace(
            req,
            join=JoinSpec(
                ("j1", "j2", "j3"), ("j1", "j2", "j3"),
                (False, False, False),
            ),
        )
        result = analyze_join(ordinary)
        # 两个 NULL 键组被跳过，只剩 (1,a,p) 的 2x2=4
        self.assertEqual((result.min_rows, result.max_rows), (4, 4))
        verdict = oracle.oracle_analyze(ordinary)
        self.assertEqual((verdict["min"], verdict["max"]), (4, 4))


if __name__ == "__main__":
    unittest.main(verbosity=2)
