"""合并求解的正常场景与边界场景测试。"""

import unittest

from policy_merge.model import (
    L,
    M,
    MergeSpec,
    PosetSpec,
    R,
    solve,
)
from policy_merge.solver import SearchLimitError
from tests._helpers import verify_result, brute_force_optimum


def chain_spec():
    """左 3 链 0<1<2，右 2 链 open<secret；一组互认。"""
    left = PosetSpec(
        name="A 馆",
        labels=("0", "1", "2"),
        order=(("0", "1"), ("1", "2")),
    )
    right = PosetSpec(
        name="B 馆",
        labels=("open", "secret"),
        order=(("open", "secret"),),
    )
    return MergeSpec(
        left=left,
        right=right,
        recognize=((L("0"), R("open")),),
        distinguish=((L("2"), R("secret")),),
        intermediates=(),
        allowed_relations=(
            (L("1"), R("secret")),
            (R("secret"), L("1")),
        ),
        max_levels=8,
    )


class TestBasicMerge(unittest.TestCase):
    def test_chain_merge_optimal_and_invariants(self):
        spec = chain_spec()
        result = solve(spec)
        self.assertTrue(result.feasible)
        verify_result(spec, result)
        # 5 个原始标签 - 1 个识别 = 4 个元素，无需中间等级。
        self.assertEqual(len(result.elements), 4)
        self.assertEqual(result.new_level_count, 0)
        # 暴力枚举确认 (k, extra) 最优：补一条跨侧边会经传递闭包
        # 推出两个新增非自反有序对。
        best, _ = brute_force_optimum(spec)
        self.assertEqual(result.cost, best)
        self.assertEqual(result.new_relation_count, 2)
        # 区分对没有被等同。
        mapped = dict(result.mapping)
        self.assertNotEqual(mapped[L("2")], mapped[R("secret")])

    def test_mapping_and_table_pairwise(self):
        result = solve(chain_spec())
        mapped = dict(result.mapping)
        # 互认标签落在同一元素。
        self.assertEqual(mapped[L("0")], mapped[R("open")])
        # 表中每对元素恰好一行，且自反对 lub=glb=自身。
        diag = [row for row in result.table if row.a == row.b]
        self.assertEqual(len(diag), len(result.elements))
        for row in diag:
            self.assertEqual(row.lub, row.a)
            self.assertEqual(row.glb, row.a)

    def test_intermediate_required_when_antichain_meets_chain(self):
        # 左 antichain {x,y}（无共同上界），右单点 z 作为共同下界；
        # 要成为格必须引入中间等级 m 作为 x,y 的共同上界（菱形）。
        left = PosetSpec("A", ("x", "y"), ())
        right = PosetSpec("B", ("z",), ())
        spec = MergeSpec(
            left=left,
            right=right,
            recognize=(),
            distinguish=(),
            intermediates=("m",),
            allowed_relations=(
                (R("z"), L("x")),
                (R("z"), L("y")),
                (L("x"), M("m")),
                (L("y"), M("m")),
            ),
            max_levels=8,
        )
        result = solve(spec)
        self.assertTrue(result.feasible)
        verify_result(spec, result)
        best, _ = brute_force_optimum(spec)
        self.assertEqual(result.cost, best)
        self.assertEqual(result.new_level_count, 1)

    def test_no_intermediate_means_unsat_for_same_antichain_case(self):
        left = PosetSpec("A", ("x", "y"), ())
        right = PosetSpec("B", ("z",), ())
        spec = MergeSpec(
            left=left,
            right=right,
            intermediates=(),
            allowed_relations=(
                (R("z"), L("x")),
                (R("z"), L("y")),
            ),
            max_levels=8,
        )
        result = solve(spec)
        self.assertFalse(result.feasible)
        self.assertIsNotNone(result.conflict)

    def test_max_levels_boundary_enforced(self):
        # 3 链与 3 链、无互认：需要 6 个元素；max_levels=5 时无解，
        # 放宽到 6 时有解。
        left = PosetSpec("A", ("a1", "a2", "a3"), (("a1", "a2"), ("a2", "a3")))
        right = PosetSpec("B", ("b1", "b2", "b3"), (("b1", "b2"), ("b2", "b3")))
        allowed = tuple(
            (L(la), R(lb))
            for la in ("a1", "a2", "a3")
            for lb in ("b1", "b2", "b3")
        ) + tuple(
            (R(lb), L(la))
            for la in ("a1", "a2", "a3")
            for lb in ("b1", "b2", "b3")
        )
        common = dict(
            left=left,
            right=right,
            recognize=(),
            distinguish=(),
            intermediates=(),
            allowed_relations=allowed,
        )
        tight = solve(MergeSpec(**common, max_levels=5))
        self.assertFalse(tight.feasible)
        relaxed = solve(MergeSpec(**common, max_levels=6))
        self.assertTrue(relaxed.feasible)
        verify_result(MergeSpec(**common, max_levels=6), relaxed)

    def test_eight_level_limit_accepted(self):
        # 合并后恰好 8 级（4+4，无互认），处于题面上限。
        left = PosetSpec(
            "A", tuple(f"a{i}" for i in range(4)),
            tuple((f"a{i}", f"a{i+1}") for i in range(3)),
        )
        right = PosetSpec(
            "B", tuple(f"b{i}" for i in range(4)),
            tuple((f"b{i}", f"b{i+1}") for i in range(3)),
        )
        allowed = tuple(
            (L(f"a{i}"), R(f"b{j}")) for i in range(4) for j in range(4)
        ) + tuple(
            (R(f"b{j}"), L(f"a{i}")) for i in range(4) for j in range(4)
        )
        spec = MergeSpec(
            left=left,
            right=right,
            intermediates=(),
            allowed_relations=allowed,
            max_levels=8,
        )
        result = solve(spec)
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.elements), 8)
        verify_result(spec, result)

    def test_validation_errors(self):
        left = PosetSpec("A", ("x",), ())
        right = PosetSpec("B", ("y",), ())
        with self.assertRaises(ValueError):
            # 同侧互认不合法。
            MergeSpec(
                left=left, right=right,
                recognize=((L("x"), L("x")),),
            ).validate()
        with self.assertRaises(ValueError):
            # 同一对同时互认与禁止互认。
            MergeSpec(
                left=left, right=right,
                recognize=((L("x"), R("y")),),
                distinguish=((L("x"), R("y")),),
            ).validate()
        with self.assertRaises(ValueError):
            # 中间等级未声明。
            MergeSpec(
                left=left, right=right,
                allowed_relations=((L("x"), M("ghost")),),
            ).validate()

    def test_search_budget_guard(self):
        left = PosetSpec("A", ("x", "y"), ())
        right = PosetSpec("B", ("z",), ())
        spec = MergeSpec(
            left=left,
            right=right,
            intermediates=("m",),
            allowed_relations=(
                (L("x"), M("m")),
                (L("y"), M("m")),
                (M("m"), R("z")),
            ),
        )
        with self.assertRaises(SearchLimitError):
            solve(spec, node_budget=1)


if __name__ == "__main__":
    unittest.main()
