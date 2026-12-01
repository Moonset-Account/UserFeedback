"""最优费用、命名不变性与交错识别场景测试（含暴力枚举交叉验证）。"""

import unittest

from policy_merge.model import (
    L,
    M,
    MergeSpec,
    PosetSpec,
    R,
    solve,
)
from tests._helpers import brute_force_optimum, verify_result


def _rename_ref(ref, mapping_l, mapping_r, mapping_m):
    side, name = ref
    if side == "L":
        return (side, mapping_l[name])
    if side == "R":
        return (side, mapping_r[name])
    return (side, mapping_m[name])


def rename_spec(spec, mapping_l, mapping_r, mapping_m):
    """按双射重命名全部标签，生成同构输入。"""
    nl = tuple(mapping_l[x] for x in spec.left.labels)
    nr = tuple(mapping_r[x] for x in spec.right.labels)
    no_l = tuple((mapping_l[a], mapping_l[b]) for a, b in spec.left.order)
    no_r = tuple((mapping_r[a], mapping_r[b]) for a, b in spec.right.order)
    return MergeSpec(
        left=PosetSpec(spec.left.name, nl, no_l),
        right=PosetSpec(spec.right.name, nr, no_r),
        recognize=tuple(
            tuple(_rename_ref(r, mapping_l, mapping_r, mapping_m) for r in pair)
            for pair in spec.recognize
        ),
        distinguish=tuple(
            tuple(_rename_ref(r, mapping_l, mapping_r, mapping_m) for r in pair)
            for pair in spec.distinguish
        ),
        intermediates=tuple(mapping_m[x] for x in spec.intermediates),
        allowed_relations=tuple(
            tuple(_rename_ref(r, mapping_l, mapping_r, mapping_m) for r in pair)
            for pair in spec.allowed_relations
        ),
        max_levels=spec.max_levels,
    )


def specs_for_brute_force():
    """一组小型合成场景，全部适合暴力枚举。"""
    out = []

    # 1. 双菱形，互认底与顶。
    diamond = lambda prefix: PosetSpec(
        prefix,
        (f"{prefix}bot", f"{prefix}a", f"{prefix}b", f"{prefix}top"),
        (
            (f"{prefix}bot", f"{prefix}a"),
            (f"{prefix}bot", f"{prefix}b"),
            (f"{prefix}a", f"{prefix}top"),
            (f"{prefix}b", f"{prefix}top"),
        ),
    )
    out.append(
        MergeSpec(
            left=diamond("L"),
            right=diamond("R"),
            recognize=(
                (L("Lbot"), R("Rbot")),
                (L("Ltop"), R("Rtop")),
            ),
            distinguish=(
                (L("La"), R("Ra")),
                (L("Lb"), R("Rb")),
            ),
            intermediates=(),
            allowed_relations=(
                (L("La"), R("Ra")),
                (R("Ra"), L("La")),
                (L("La"), R("Rb")),
                (R("Rb"), L("La")),
                (L("Lb"), R("Ra")),
                (R("Ra"), L("Lb")),
                (L("Lb"), R("Rb")),
                (R("Rb"), L("Lb")),
            ),
            max_levels=8,
        )
    )

    # 2. antichain 两标签需要一个中间等级作为共同上界才能成格；
    #    右侧单点通过互认成为共同下界（菱形结构 bot < x,y < m）。
    out.append(
        MergeSpec(
            left=PosetSpec("A", ("x", "y"), ()),
            right=PosetSpec("B", ("z",), ()),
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
    )

    # 3. 交错识别：两条相互独立的跨侧互认边在识别图中交错排列。
    #    两侧都是 2 链，互认后骨架本身就是 2 元素链（格），
    #    枚举必须在“都不取 / 取其一 / 都取”中找到识别最充分的解。
    out.append(
        MergeSpec(
            left=PosetSpec("A", ("a1", "a2"), (("a1", "a2"),)),
            right=PosetSpec("B", ("b1", "b2"), (("b1", "b2"),)),
            recognize=(
                (L("a1"), R("b1")),
                (L("a2"), R("b2")),
            ),
            distinguish=(),
            intermediates=(),
            allowed_relations=(
                (L("a1"), R("b2")),
                (R("b1"), L("a2")),
            ),
            max_levels=8,
        )
    )

    # 4. 两条 2 链，部分互认 + 区分，跨侧补边。
    out.append(
        MergeSpec(
            left=PosetSpec("A", ("lo", "hi"), (("lo", "hi"),)),
            right=PosetSpec("B", ("pub", "priv"), (("pub", "priv"),)),
            recognize=((L("lo"), R("pub")),),
            distinguish=((L("hi"), R("priv")),),
            intermediates=(),
            allowed_relations=(
                (L("hi"), R("priv")),
                (R("priv"), L("hi")),
            ),
            max_levels=8,
        )
    )
    return out


class TestOptimality(unittest.TestCase):
    def test_cost_matches_brute_force_on_all_fixtures(self):
        for spec in specs_for_brute_force():
            with self.subTest(spec=spec):
                result = solve(spec)
                self.assertTrue(result.feasible)
                verify_result(spec, result)
                best, _ = brute_force_optimum(spec)
                self.assertIsNotNone(best)
                self.assertEqual(result.cost, best)

    def test_renaming_does_not_change_optimal_cost(self):
        mapping_l = {"x": "alpha-x", "y": "beta-y", "z": "zz"}
        mapping_r = {"z": "gamma-z"}
        mapping_m = {"m": "mid-level-7"}
        for spec in specs_for_brute_force()[:2]:
            renamed = rename_spec(
                spec,
                {k: f"⟨{k}⟩" for k in spec.left.labels},
                {k: f"〔{k}〕" for k in spec.right.labels},
                {k: f"#{k}#" for k in spec.intermediates},
            )
            r1 = solve(spec)
            r2 = solve(renamed)
            self.assertTrue(r2.feasible)
            verify_result(renamed, r2)
            # 最优费用对必须完全一致。
            self.assertEqual(r1.cost, r2.cost)
            # 闭包有序对数量一致。
            self.assertEqual(
                r1.total_closure_pairs, r2.total_closure_pairs
            )
            # 识别块结构（去掉具体名字后的元素大小分布）一致。
            sizes1 = sorted(len(refs) for refs in r1.element_refs)
            sizes2 = sorted(len(refs) for refs in r2.element_refs)
            self.assertEqual(sizes1, sizes2)

    def test_interleaved_recognition_equivalence_closure(self):
        # 两条独立互认边；全部取用时得到两个双标签元素，且两侧 2 链
        # 骨架在识别后自然构成 2 元素链格，验证交错识别枚举的完整性。
        spec = specs_for_brute_force()[2]
        result = solve(spec)
        self.assertTrue(result.feasible)
        verify_result(spec, result)
        mapped = dict(result.mapping)
        self.assertEqual(mapped[L("a1")], mapped[R("b1")])
        self.assertEqual(mapped[L("a2")], mapped[R("b2")])
        self.assertNotEqual(mapped[L("a1")], mapped[L("a2")])
        # 4 个原始标签经两次识别合并为 2 个元素。
        self.assertEqual(len(result.elements), 2)
        # 骨架本身已是格，不需要新增可达关系。
        self.assertEqual(result.new_relation_count, 0)

    def test_transitive_merge_of_same_side_labels_is_rejected(self):
        # 识别链 L:a ~ R:b ~ L:c 的“全合并”会让同侧 L:a、L:c 同块，
        # 该划分必须被禁止；但只取 R:b ~ L:c 的部分识别仍合法，
        # 与 L:a<=L:c 的链组合成 2 元素链格。
        spec = MergeSpec(
            left=PosetSpec("A", ("a", "c"), (("a", "c"),)),
            right=PosetSpec("B", ("b",), ()),
            recognize=((L("a"), R("b")), (R("b"), L("c"))),
            allowed_relations=(),
        )
        result = solve(spec)
        self.assertTrue(result.feasible)
        verify_result(spec, result)
        mapped = dict(result.mapping)
        # 全合并被拦截：L:a 与 L:c 必须落在不同元素。
        self.assertNotEqual(mapped[L("a")], mapped[L("c")])
        # 合法的部分识别 R:b ~ L:c 仍然生效。
        self.assertEqual(mapped[R("b")], mapped[L("c")])
        self.assertEqual(len(result.elements), 2)

    def test_forced_same_side_identification_makes_unsat(self):
        # 左 antichain p,q 与右单点 r：要成格必须在 p,q 之间建立流向，
        # 但同 antichain 的 flow-separation 硬约束禁止；无中间等级可用。
        # 冲突核必须包含该 flow-separation 约束，移除后即有解。
        spec = MergeSpec(
            left=PosetSpec("A", ("p", "q"), ()),
            right=PosetSpec("B", ("r",), ()),
            allowed_relations=(
                (L("p"), R("r")),
                (R("r"), L("p")),
                (L("q"), R("r")),
                (R("r"), L("q")),
            ),
        )
        result = solve(spec)
        self.assertFalse(result.feasible)
        core_ids = result.conflict.constraint_ids
        self.assertTrue(any(cid.startswith("flowsep") for cid in core_ids))
        # 移除证据可独立复算。
        for w in result.conflict.removal_witnesses:
            if w["removed"].startswith("flowsep"):
                self.assertTrue(w["feasible"])

    def test_distinguish_blocks_identification(self):
        # 互认边同时被 distinguish 禁止时，划分枚举必须跳过合并。
        spec = MergeSpec(
            left=PosetSpec("A", ("p",), ()),
            right=PosetSpec("B", ("q",), ()),
            recognize=((L("p"), R("q")),),
            distinguish=((L("p"), R("q")),),
        )
        with self.assertRaises(ValueError):
            spec.validate()

        # 合法版本：recognize 与 distinguish 分开。
        spec2 = MergeSpec(
            left=PosetSpec("A", ("p", "q2"), ()),
            right=PosetSpec("B", ("q",), ()),
            recognize=((L("p"), R("q")),),
            distinguish=((L("q2"), R("q")),),
            intermediates=(),
            allowed_relations=(
                (L("p"), L("q2")),
                (L("q2"), L("p")),
                (L("p"), R("q")),
            ),
        )
        result = solve(spec2)
        # distinguish 使 q2 与 q 不能同块；同 antichain 又禁止 q2 与 p
        # 之间新增流向，因此无格可行。冲突核落在 flow-separation 上。
        self.assertFalse(result.feasible)
        core_ids = result.conflict.constraint_ids
        self.assertTrue(
            any(cid.startswith("flowsep") or cid.startswith("lattice")
                or cid.startswith("distinguish")
                for cid in core_ids)
        )

    def test_extra_relation_minimization_second_objective(self):
        # 同一 k 下存在多组边可行，求解器必须选新增闭包对最少者。
        # 结构：左单点 a 作底，右 antichain b,c 作中层，中间等级 m 作顶，
        # 构成菱形 a < b,c < m（b,c 同 antichain，禁止相互新增流向）。
        spec = MergeSpec(
            left=PosetSpec("A", ("a",), ()),
            right=PosetSpec("B", ("b", "c"), ()),
            intermediates=("m",),
            allowed_relations=(
                (L("a"), R("b")),
                (L("a"), R("c")),
                (R("b"), M("m")),
                (R("c"), M("m")),
                # 冗余绕路边：选它会经闭包推出更多有序对，应被淘汰。
                (L("a"), M("m")),
            ),
            max_levels=8,
        )
        result = solve(spec)
        self.assertTrue(result.feasible)
        verify_result(spec, result)
        best, _ = brute_force_optimum(spec)
        self.assertEqual(result.cost, best)
        # 必须引入 1 个中间等级；菱形闭包含 5 个非自反对（4 条边 +
        # 底到顶的传递对），暴力枚举确认这是最小费用。
        self.assertEqual(result.new_level_count, 1)
        self.assertEqual(result.new_relation_count, 5)


if __name__ == "__main__":
    unittest.main()
