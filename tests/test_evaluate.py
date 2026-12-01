"""五类算子的袋语义与空值规则单元测试（直接构造实例）。"""

import unittest

from bagquery import (
    Bag,
    Distinct,
    EquiJoin,
    LeftOuterJoin,
    Project,
    QueryShapeError,
    Relation,
    Scan,
    Union,
    evaluate,
)
from bagquery.testing import make_relation


def instance_with(**tables):
    """``{表名: (列名序列, {行: 重数})}`` -> 求值用 Instance。"""
    return {
        name: Relation(columns=tuple(columns), bag=Bag(counts))
        for name, (columns, counts) in tables.items()
    }


class TestProjection(unittest.TestCase):
    def test_projection_keeps_and_merges_multiplicities(self):
        inst = instance_with(
            L=(("a", "b"), {(1, "x"): 2, (1, "y"): 3, (2, "x"): 1})
        )
        result = evaluate(Project(Scan("L"), (0,)), inst)
        self.assertEqual(result.bag.as_dict(), {(1,): 5, (2,): 1})
        self.assertEqual(result.columns, ("a",))

    def test_projection_can_repeat_columns(self):
        inst = instance_with(L=(("a", "b"), {(1, 2): 1}))
        result = evaluate(Project(Scan("L"), (0, 0, 1)), inst)
        self.assertEqual(result.bag.as_dict(), {(1, 1, 2): 1})


class TestEquiJoin(unittest.TestCase):
    def test_inner_join_multiplies_multiplicities(self):
        inst = instance_with(
            L=(("k", "a"), {(1, "x"): 2, (2, "p"): 1}),
            R=(("k", "b"), {(1, "y"): 3, (2, "z"): 1, (3, "q"): 1}),
        )
        node = EquiJoin(Scan("L"), Scan("R"), ((0, 0),))
        result = evaluate(node, inst)
        # (1,'x')×2 与 (1,'y')×3 -> 输出重数 6；(2,'p')×1 × (2,'z')×1 -> 1
        self.assertEqual(
            result.bag.as_dict(),
            {
                (1, "x", 1, "y"): 6,
                (2, "p", 2, "z"): 1,
            },
        )
        self.assertEqual(result.columns, ("k", "a", "k", "b"))

    def test_null_join_key_is_unknown_even_when_both_null(self):
        inst = instance_with(
            L=(("k",), {(None,): 2, (1,): 1}),
            R=(("k",), {(None,): 5, (1,): 1}),
        )
        result = evaluate(EquiJoin(Scan("L"), Scan("R"), ((0, 0),)), inst)
        # NULL=NULL 按未知处理：只有 k=1 的一对匹配，重数 1*1=1
        self.assertEqual(result.bag.as_dict(), {(1, 1): 1})

    def test_null_on_one_side_breaks_conjunction(self):
        # 两个合取条件：L.k=R.k 且 L.g=R.g；含 NULL 的键不匹配。
        inst = instance_with(
            L=(("k", "g", "a"), {(1, None, "L"): 1, (1, 7, "L2"): 1}),
            R=(("k", "g", "b"), {(1, None, "R"): 1, (1, 7, "R2"): 1}),
        )
        result = evaluate(
            EquiJoin(Scan("L"), Scan("R"), ((0, 0), (1, 1))), inst
        )
        # 只有 (1,7)=(1,7) 一对；两边 g 为 NULL 的行按未知不匹配。
        self.assertEqual(result.bag.as_dict(), {(1, 7, "L2", 1, 7, "R2"): 1})

    def test_multiple_equality_conditions_conjunction(self):
        inst = instance_with(
            L=(("k", "g", "a"), {(1, 7, "x"): 1, (1, 8, "y"): 1}),
            R=(("k", "g", "b"), {(1, 7, "p"): 1, (1, 9, "q"): 1}),
        )
        result = evaluate(
            EquiJoin(Scan("L"), Scan("R"), ((0, 0), (1, 1))), inst
        )
        self.assertEqual(result.bag.as_dict(), {(1, 7, "x", 1, 7, "p"): 1})

    def test_empty_on_is_cross_product(self):
        inst = instance_with(L=(("a",), {(1,): 2}), R=(("b",), {(9,): 3}))
        result = evaluate(EquiJoin(Scan("L"), Scan("R"), ()), inst)
        self.assertEqual(result.bag.as_dict(), {(1, 9): 6})


class TestLeftOuterJoin(unittest.TestCase):
    def test_unmatched_left_row_gets_null_extension_and_keeps_count(self):
        inst = instance_with(
            L=(("k", "a"), {(1, "x"): 2, (2, "y"): 1}),
            R=(("k", "b"), {(1, "b1"): 1}),
        )
        node = LeftOuterJoin(Scan("L"), Scan("R"), ((0, 0),))
        result = evaluate(node, inst)
        # R 有两列 (k,b)，未匹配左行补两个 NULL
        self.assertEqual(
            result.bag.as_dict(),
            {
                (1, "x", 1, "b1"): 2,
                (2, "y", None, None): 1,
            },
        )

    def test_null_key_left_row_is_preserved_with_null_padding(self):
        inst = instance_with(
            L=(("k", "a"), {(None, "n"): 2}),
            R=(("k", "b"), {(None, "r"): 9, (1, "x"): 1}),
        )
        result = evaluate(
            LeftOuterJoin(Scan("L"), Scan("R"), ((0, 0),)), inst
        )
        # 空值按未知，左行不匹配任何右行 -> 补 R 的两列 NULL，重数保持 2
        self.assertEqual(result.bag.as_dict(), {(None, "n", None, None): 2})

    def test_left_join_with_multiple_right_matches_multiplies(self):
        inst = instance_with(
            L=(("k", "a"), {(1, "x"): 1}),
            R=(("k", "b"), {(1, "r1"): 2, (1, "r2"): 3}),
        )
        result = evaluate(
            LeftOuterJoin(Scan("L"), Scan("R"), ((0, 0),)), inst
        )
        self.assertEqual(
            result.bag.as_dict(),
            {(1, "x", 1, "r1"): 2, (1, "x", 1, "r2"): 3},
        )

    def test_matched_left_row_does_not_also_get_null_padding(self):
        inst = instance_with(
            L=(("k",), {(1,): 1}),
            R=(("k", "b"), {(1, "m"): 1}),
        )
        result = evaluate(
            LeftOuterJoin(Scan("L"), Scan("R"), ((0, 0),)), inst
        )
        self.assertEqual(result.bag.as_dict(), {(1, 1, "m"): 1})
        self.assertNotIn((1, None, None), result.bag.as_dict())

    def test_unmatched_count_uses_left_multiplicity_not_distinct(self):
        # 同一左行在袋中重数为 4 且无匹配 -> null 补全行重数也是 4
        inst = instance_with(L=(("k",), {(7,): 4}), R=(("k",), {(1,): 1}))
        result = evaluate(
            LeftOuterJoin(Scan("L"), Scan("R"), ((0, 0),)), inst
        )
        self.assertEqual(result.bag.as_dict(), {(7, None): 4})


class TestDistinct(unittest.TestCase):
    def test_collapses_multiplicities(self):
        inst = {"T": make_relation(("a", "b"), Bag({(1, "x"): 5, (2, "y"): 2}))}
        result = evaluate(Distinct(Scan("T")), inst)
        self.assertEqual(result.bag.as_dict(), {(1, "x"): 1, (2, "y"): 1})

    def test_nulls_at_same_position_compare_equal(self):
        inst = {
            "T": make_relation(
                ("a", "b"),
                Bag.from_rows([(1, None), (1, None), (1, None), (None, None)]),
            )
        }
        result = evaluate(Distinct(Scan("T")), inst)
        self.assertEqual(result.bag.as_dict(), {(1, None): 1, (None, None): 1})

    def test_distinct_after_projection_treats_projected_nulls_equal(self):
        inst = {
            "T": make_relation(
                ("a", "b"),
                Bag.from_rows([(1, None), (2, None), (3, "z")]),
            )
        }
        result = evaluate(Distinct(Project(Scan("T"), (1,))), inst)
        self.assertEqual(result.bag.as_dict(), {(None,): 1, ("z",): 1})


class TestUnion(unittest.TestCase):
    def test_bag_union_adds_multiplicities_including_overlap(self):
        inst = instance_with(
            L=(("a",), {(1,): 2, (2,): 1}),
            R=(("a",), {(1,): 3, (3,): 4}),
        )
        result = evaluate(Union(Scan("L"), Scan("R")), inst)
        self.assertEqual(result.bag.as_dict(), {(1,): 5, (2,): 1, (3,): 4})

    def test_union_then_distinct_collapses_cross_side_duplicates(self):
        inst = instance_with(
            L=(("a",), {(1,): 2}),
            R=(("a",), {(1,): 3}),
        )
        result = evaluate(Distinct(Union(Scan("L"), Scan("R"))), inst)
        self.assertEqual(result.bag.as_dict(), {(1,): 1})

    def test_union_arity_mismatch_raises_shape_error(self):
        inst = instance_with(
            L=(("a",), {(1,): 1}),
            R=(("a", "b"), {(1, 2): 1}),
        )
        with self.assertRaises(QueryShapeError):
            evaluate(Union(Scan("L"), Scan("R")), inst)


class TestSharedReference(unittest.TestCase):
    def test_same_table_scanned_twice_shares_one_bag(self):
        relation = make_relation(("k",), Bag({(1,): 3}))
        inst = {"T": relation}
        self.assertIs(evaluate(Scan("T"), inst), relation)
        node = EquiJoin(Scan("T"), Scan("T"), ((0, 0),))
        result = evaluate(node, inst)
        # 同一个袋：3 份相同左行 × 3 份相同右行 = 9
        self.assertEqual(result.bag.as_dict(), {(1, 1): 9})

    def test_unknown_table_raises(self):
        with self.assertRaises(QueryShapeError):
            evaluate(Scan("Ghost"), {})


if __name__ == "__main__":
    unittest.main()
