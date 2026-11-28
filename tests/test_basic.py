"""正常场景：小例手工枚举回算体积，并由方案恢复快照摘要与顺序。"""

import unittest

from backup_pack import (
    Encoding,
    PlanRequest,
    Snapshot,
    brute_force_plan,
    plan_packing,
    restore_snapshot,
    verify_plan,
)
from backup_pack.model import DELTA, FULL


def build_catalog():
    """4 个块、9 种编码的合成库。

    完整编码统一 100 字节；差分链越短越便宜，另放两条更贵的差分
    用来验证规划器不会被次优编码误导。
    """
    return [
        Encoding(1, "B0", FULL, 100),
        Encoding(2, "B1", FULL, 100),
        Encoding(3, "B1", DELTA, 30, parent="B0"),
        Encoding(4, "B2", FULL, 100),
        Encoding(5, "B2", DELTA, 20, parent="B1"),
        Encoding(6, "B3", FULL, 100),
        Encoding(7, "B3", DELTA, 25, parent="B1"),
        Encoding(8, "B2", DELTA, 90, parent="B0"),
        Encoding(9, "B3", DELTA, 10, parent="B2"),
    ]


def build_snapshots():
    return (
        Snapshot("s1", ("B0", "B1", "B2")),
        Snapshot("s2", ("B1", "B3", "B2")),
        # 同一块重复出现、跨快照共享祖先
        Snapshot("s3", ("B1", "B1", "B0")),
    )


class BasicPlanningTest(unittest.TestCase):
    def test_two_block_example_explicit_enumeration(self):
        """两块小例：手工列出全部合法组合并回算体积。"""
        encodings = [
            Encoding(1, "A", FULL, 10),
            Encoding(2, "B", FULL, 10),
            Encoding(3, "B", DELTA, 4, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=1,
        )
        # 闭包块为 {A, B}：A 只能选编码 1；B 可选 2（完整）或 3（差分）
        # 组合 (1,2) -> 10+10=20；组合 (1,3) -> 10+4=14，均合法
        plan = plan_packing(request)
        self.assertEqual(plan.chosen_encoding_ids, (1, 3))
        self.assertEqual(plan.total_bytes, 14)
        self.assertEqual(
            plan.total_bytes,
            sum(e.size for e in encodings
                if e.encoding_id in plan.chosen_encoding_ids),
        )

        brute = brute_force_plan(request)
        self.assertEqual(brute.chosen_encoding_ids, plan.chosen_encoding_ids)
        self.assertEqual(brute.total_bytes, plan.total_bytes)

    def test_depth_zero_forces_full_encodings(self):
        encodings = [
            Encoding(1, "A", FULL, 10),
            Encoding(2, "B", FULL, 10),
            Encoding(3, "B", DELTA, 4, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=0,
        )
        plan = plan_packing(request)
        self.assertEqual(plan.chosen_encoding_ids, (1, 2))
        self.assertEqual(plan.total_bytes, 20)
        self.assertEqual(verify_plan(plan, request), {"A": 0, "B": 0})

    def test_four_block_shared_ancestor_optimum(self):
        request = PlanRequest(
            encodings=build_catalog(),
            snapshots=build_snapshots(),
            selected_snapshot_ids=("s1", "s2"),
            max_delta_depth=2,
        )
        plan = plan_packing(request)
        # 手工最优：B0 完整 100；B1 差分 B0 30；B2 差分 B1 20；
        # B3 差分 B1 25（B3->B2->B1->B0 需 3 层且更贵，不取）
        self.assertEqual(plan.chosen_encoding_ids, (1, 3, 5, 7))
        self.assertEqual(plan.total_bytes, 175)

        brute = brute_force_plan(request)
        self.assertEqual(brute.chosen_encoding_ids, plan.chosen_encoding_ids)
        self.assertEqual(brute.total_bytes, plan.total_bytes)
        self.assertEqual(
            plan.block_encoding,
            {"B0": 1, "B1": 3, "B2": 5, "B3": 7},
        )
        lengths = verify_plan(plan, request)
        self.assertEqual(lengths, {"B0": 0, "B1": 1, "B2": 2, "B3": 2})

    def test_restore_reproduces_digests_and_order(self):
        request = PlanRequest(
            encodings=build_catalog(),
            snapshots=build_snapshots(),
            selected_snapshot_ids=("s1", "s2", "s3"),
            max_delta_depth=2,
        )
        plan = plan_packing(request)
        brute = brute_force_plan(request)
        self.assertEqual(brute.chosen_encoding_ids, plan.chosen_encoding_ids)

        r1 = restore_snapshot("s1", plan, request)
        self.assertEqual(r1.block_digests, ("B0", "B1", "B2"))
        self.assertEqual(
            [item.chain for item in r1.blocks],
            [(1,), (3, 1), (5, 3, 1)],
        )
        self.assertEqual(
            [item.delta_depth for item in r1.blocks], [0, 1, 2]
        )

        r2 = restore_snapshot("s2", plan, request)
        self.assertEqual(r2.block_digests, ("B1", "B3", "B2"))
        self.assertEqual(
            [item.chain for item in r2.blocks],
            [(3, 1), (7, 3, 1), (5, 3, 1)],
        )

        # 重复块引用：同一编码被读两次，顺序与原快照一致
        r3 = restore_snapshot("s3", plan, request)
        self.assertEqual(r3.block_digests, ("B1", "B1", "B0"))
        self.assertEqual(
            [item.chain for item in r3.blocks],
            [(3, 1), (3, 1), (1,)],
        )

        verify_plan(plan, request)

    def test_manifest_matches_original_snapshot_sequence(self):
        request = PlanRequest(
            encodings=build_catalog(),
            snapshots=build_snapshots(),
            selected_snapshot_ids=("s2",),
            max_delta_depth=3,
        )
        plan = plan_packing(request)
        self.assertEqual(plan.manifest, {"s2": ("B1", "B3", "B2")})
        verify_plan(plan, request)


if __name__ == "__main__":
    unittest.main()
