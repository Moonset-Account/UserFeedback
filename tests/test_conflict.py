"""无解场景与极小冲突核（MUS）测试。"""

import unittest

from policy_merge.model import (
    L,
    MergeSpec,
    PosetSpec,
    R,
    solve,
)
from policy_merge.solver import _core_solve, build_constraint_index
from tests._helpers import verify_result


def diamond(side_prefix):
    return PosetSpec(
        side_prefix,
        (f"{side_prefix}bot", f"{side_prefix}a", f"{side_prefix}b", f"{side_prefix}top"),
        (
            (f"{side_prefix}bot", f"{side_prefix}a"),
            (f"{side_prefix}bot", f"{side_prefix}b"),
            (f"{side_prefix}a", f"{side_prefix}top"),
            (f"{side_prefix}b", f"{side_prefix}top"),
        ),
    )


class TestConflictCore(unittest.TestCase):
    def _assert_mus_minimal(self, spec):
        result = solve(spec)
        self.assertFalse(result.feasible)
        conflict = result.conflict
        self.assertIsNotNone(conflict)
        cindex = build_constraint_index(spec, spec.left.build(), spec.right.build())
        full = set(cindex.all_ids)
        structural = {
            cindex.allow_id, cindex.lattice_id, cindex.size_id,
        }
        core = set(conflict.constraint_ids)

        # 核非空，且是全集的子集。
        self.assertTrue(core)
        self.assertTrue(core <= full)
        # 每条 id 都有可读描述。
        desc_ids = {cid for cid, _ in conflict.descriptions}
        self.assertEqual(desc_ids, core)

        # 独立复核：启用核中全部约束（结构约束恒启用）仍无解。
        verdict, _ = _core_solve(
            spec,
            disabled=full - (core | structural),
            node_budget=2_000_000,
        )
        self.assertEqual(verdict, "unsat")

        # 极小性：核中每条约束都有“移除即有解”的内建证据，
        # 这里独立复算一次。业务约束从启用集合移除；结构约束直接禁用。
        witness_removed = {w["removed"] for w in conflict.removal_witnesses}
        self.assertEqual(witness_removed, core)
        for witness in conflict.removal_witnesses:
            cid = witness["removed"]
            if cid in structural:
                disabled_trial = {cid}
            else:
                disabled_trial = full - ((core | structural) - {cid})
            verdict2, sol = _core_solve(
                spec, disabled=disabled_trial, node_budget=2_000_000
            )
            self.assertEqual(verdict2, "sat")
            self.assertTrue(witness["feasible"])
            self.assertEqual(witness["cost"], (sol.k, sol.extra))

    def test_diamond_missing_allowed_edge(self):
        # 底、顶互认；中层两元素必须保持区分；只给 3 条允许边，
        # 两个中层元素之间无法补出共同下界。max_levels=4 又禁止引入
        # 中间等级，因此冲突核落在规模约束上。
        left = diamond("L")
        right = diamond("R")
        spec = MergeSpec(
            left=left,
            right=right,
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
                (L("La"), R("Rb")),
                (L("Lb"), R("Ra")),
            ),
            max_levels=4,
        )
        self._assert_mus_minimal(spec)
        core = set(solve(spec).conflict.constraint_ids)
        self.assertEqual(core, {"size:max<=4"})

    def test_allow_constraint_is_the_conflict(self):
        # 规模充裕（max_levels=8）且无中间等级，但允许边集合为空，
        # 两个独立单点无法补成格；移除 allow 约束后可自由加边成格。
        left = PosetSpec("A", ("a",), ())
        right = PosetSpec("B", ("b",), ())
        spec = MergeSpec(
            left=left,
            right=right,
            recognize=(),
            distinguish=(),
            intermediates=(),
            allowed_relations=(),
            max_levels=8,
        )
        self._assert_mus_minimal(spec)
        core = set(solve(spec).conflict.constraint_ids)
        self.assertIn("allow:all", core)

        # 对照：给出一条允许边后即有解（2 元素链是格）。
        spec_ok = MergeSpec(
            left=left,
            right=right,
            allowed_relations=((L("a"), R("b")),),
            max_levels=8,
        )
        ok = solve(spec_ok)
        self.assertTrue(ok.feasible)
        verify_result(spec_ok, ok)

    def test_size_limit_is_the_conflict(self):
        # 两条 2 链通过两组互认可压成 2 元素链格（识别后骨架自成格，
        # 无需任何新增边）；把 max_levels 压到 1，唯一障碍就是规模。
        left = PosetSpec("A", ("a1", "a2"), (("a1", "a2"),))
        right = PosetSpec("B", ("b1", "b2"), (("b1", "b2"),))
        spec = MergeSpec(
            left=left,
            right=right,
            recognize=(
                (L("a1"), R("b1")),
                (L("a2"), R("b2")),
            ),
            distinguish=(),
            intermediates=(),
            allowed_relations=(),
            max_levels=1,
        )
        self._assert_mus_minimal(spec)
        core = solve(spec).conflict.constraint_ids
        self.assertEqual(core, ("size:max<=1",))

    def test_size_conflict_with_recognition_needed(self):
        # 三对互认把 6 个元素压到 3 个，识别后构成一条 3 链（合法格）。
        # max_levels=2 时唯一障碍是规模约束；移除后即有解。
        left = PosetSpec(
            "A", ("a1", "a2", "a3"), (("a1", "a2"), ("a2", "a3"))
        )
        right = PosetSpec(
            "B", ("b1", "b2", "b3"), (("b1", "b2"), ("b2", "b3"))
        )
        spec = MergeSpec(
            left=left,
            right=right,
            recognize=(
                (L("a1"), R("b1")),
                (L("a2"), R("b2")),
                (L("a3"), R("b3")),
            ),
            distinguish=(),
            intermediates=(),
            allowed_relations=(),
            max_levels=2,
        )
        self._assert_mus_minimal(spec)
        core = set(solve(spec).conflict.constraint_ids)
        self.assertEqual(core, {"size:max<=2"})

        # 对照：放宽到 3 即可满足，且无需新增关系。
        ok = solve(MergeSpec(
            left=left, right=right,
            recognize=(
                (L("a1"), R("b1")),
                (L("a2"), R("b2")),
                (L("a3"), R("b3")),
            ),
            allowed_relations=(),
            max_levels=3,
        ))
        self.assertTrue(ok.feasible)
        self.assertEqual(len(ok.elements), 3)
        self.assertEqual(ok.new_relation_count, 0)

    def test_flow_separation_appears_in_core(self):
        # 左侧 antichain 两标签要并入同一个格，只能在它们之间新增流向，
        # 但 flow-separation 禁止；同时没有中间等级可用。
        spec = MergeSpec(
            left=PosetSpec("A", ("p", "q"), ()),
            right=PosetSpec("B", ("r",), ()),
            recognize=(),
            distinguish=(),
            intermediates=(),
            allowed_relations=(
                (L("p"), R("r")),
                (R("r"), L("p")),
                (L("q"), R("r")),
                (R("r"), L("q")),
                (L("p"), L("q")),
                (L("q"), L("p")),
            ),
            max_levels=8,
        )
        self._assert_mus_minimal(spec)
        core = set(solve(spec).conflict.constraint_ids)
        self.assertTrue(
            any(cid.startswith("flowsep:") for cid in core)
            or "lattice:all" in core
        )

    def test_conflict_descriptions_are_human_readable(self):
        left = PosetSpec("A", ("a1", "a2"), (("a1", "a2"),))
        right = PosetSpec("B", ("b1", "b2"), (("b1", "b2"),))
        spec = MergeSpec(
            left=left,
            right=right,
            max_levels=3,
            allowed_relations=(
                (L("a1"), R("b1")),
                (R("b1"), L("a1")),
                (L("a2"), R("b2")),
                (R("b2"), L("a2")),
            ),
        )
        conflict = solve(spec).conflict
        joined = " ".join(text for _, text in conflict.descriptions)
        self.assertIn("级数", joined)
        for cid, text in conflict.descriptions:
            self.assertTrue(len(text) > 5)


if __name__ == "__main__":
    unittest.main()
