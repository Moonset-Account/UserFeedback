"""边界与交错场景：依赖环拆开、深度上限、同价决胜、共享祖先、不可行。"""

import unittest

from backup_pack import (
    Encoding,
    InfeasiblePlanError,
    PlanRequest,
    Snapshot,
    brute_force_plan,
    plan_packing,
    verify_plan,
)
from backup_pack.model import DELTA, FULL


def assert_matches_bruteforce(testcase, request):
    plan = plan_packing(request)
    brute = brute_force_plan(request)
    testcase.assertEqual(
        plan.chosen_encoding_ids, brute.chosen_encoding_ids
    )
    testcase.assertEqual(plan.total_bytes, brute.total_bytes)
    testcase.assertEqual(
        plan.block_encoding, brute.block_encoding
    )
    verify_plan(plan, request)
    return plan


class CycleTest(unittest.TestCase):
    def test_two_block_cycle_falls_back_to_splittable_encoding(self):
        # A、B 互相差分构成环；都另有完整编码，且存在「一半拆开」的混选
        encodings = [
            Encoding(1, "A", DELTA, 10, parent="B"),
            Encoding(2, "B", DELTA, 10, parent="A"),
            Encoding(3, "A", FULL, 100),
            Encoding(4, "B", FULL, 50),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=2,
        )
        # 环组合 (1,2) 非法；(1,4)=60 合法（A->B 完整）；
        # (2,3)=110；(3,4)=150
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.chosen_encoding_ids, (1, 4))
        self.assertEqual(plan.total_bytes, 60)

    def test_three_block_cycle_only_full_escape(self):
        encodings = [
            Encoding(1, "A", DELTA, 1, parent="C"),
            Encoding(2, "B", DELTA, 1, parent="A"),
            Encoding(3, "C", DELTA, 1, parent="B"),
            Encoding(4, "A", FULL, 100),
            Encoding(5, "B", FULL, 100),
            Encoding(6, "C", FULL, 100),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B", "C")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=5,
        )
        # 全差分是 A->C->B->A 环；最便宜的合法方案是在一处断开：
        # 一个完整 + 两条差分 = 102
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.total_bytes, 102)
        self.assertEqual(len(plan.chosen_encoding_ids), 3)

    def test_cycle_formed_only_after_other_block_assigned(self):
        # C->B->A 与 A->C 单看都不闭环，合起来才成环；
        # 规划器必须在叶子复核中识别并回退
        encodings = [
            Encoding(1, "A", DELTA, 5, parent="C"),
            Encoding(2, "B", DELTA, 5, parent="A"),
            Encoding(3, "C", DELTA, 5, parent="B"),
            Encoding(4, "C", FULL, 50),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("B",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=5,
        )
        plan = assert_matches_bruteforce(self, request)
        # 唯一无环闭包：C 完整 50，A 差分 C 5，B 差分 A 5
        self.assertEqual(plan.chosen_encoding_ids, (1, 2, 4))
        self.assertEqual(plan.total_bytes, 60)

    def test_self_parent_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            Encoding(1, "A", DELTA, 5, parent="A")


class DepthBoundaryTest(unittest.TestCase):
    def _chain_request(self, depth_limit):
        # 注意：C 的完整编码 100 字节始终是合法基线，差分闭包必须
        # 严格更便宜才会被选中。
        encodings = [
            Encoding(1, "A", FULL, 100),
            Encoding(2, "B", FULL, 100),
            Encoding(3, "B", DELTA, 10, parent="A"),
            Encoding(4, "C", FULL, 100),
            Encoding(5, "C", DELTA, 10, parent="B"),
        ]
        return PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("C",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=depth_limit,
        )

    def test_depth_limit_one_breaks_chain_halfway(self):
        # D=1：C 差分 B(10) + B 完整(100) = 110，优于 C 完整(100)?
        # 110 > 100，因此最小闭包直接取 C 完整，父块不装箱。
        plan = assert_matches_bruteforce(self, self._chain_request(1))
        self.assertEqual(plan.chosen_encoding_ids, (4,))
        self.assertEqual(plan.total_bytes, 100)
        self.assertEqual(
            verify_plan(plan, self._chain_request(1)), {"C": 0}
        )

    def test_depth_limit_two_allows_full_chain(self):
        # D=2：C->B->A 全差分闭包 10+10+100=120，仍比 C 完整 100 贵，
        # 所以最优依旧是只装 C；这里用更便宜的差分价格单独再验长链。
        plan = assert_matches_bruteforce(self, self._chain_request(2))
        self.assertEqual(plan.chosen_encoding_ids, (4,))
        self.assertEqual(plan.total_bytes, 100)

        cheap = PlanRequest(
            encodings=[
                Encoding(1, "A", FULL, 10),
                Encoding(3, "B", DELTA, 5, parent="A"),
                Encoding(5, "C", DELTA, 5, parent="B"),
                Encoding(4, "C", FULL, 100),
            ],
            snapshots=(Snapshot("s", ("C",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=2,
        )
        cheap_plan = assert_matches_bruteforce(self, cheap)
        self.assertEqual(cheap_plan.chosen_encoding_ids, (1, 3, 5))
        self.assertEqual(cheap_plan.total_bytes, 20)
        self.assertEqual(
            verify_plan(cheap_plan, cheap),
            {"A": 0, "B": 1, "C": 2},
        )

    def test_depth_limit_zero(self):
        plan = assert_matches_bruteforce(self, self._chain_request(0))
        self.assertEqual(plan.chosen_encoding_ids, (4,))
        self.assertEqual(plan.total_bytes, 100)


class TieBreakTest(unittest.TestCase):
    def test_equal_cost_chooses_lexicographically_smallest_id_sequence(self):
        encodings = [
            Encoding(1, "A", FULL, 10),
            Encoding(2, "B", FULL, 10),
            Encoding(3, "B", DELTA, 10, parent="A"),
            Encoding(4, "C", FULL, 10),
            Encoding(5, "C", DELTA, 10, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B", "C")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=2,
        )
        # 四种方案同为 30 字节：(1,2,4)、(1,2,5)、(1,3,4)、(1,3,5)
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.chosen_encoding_ids, (1, 2, 4))

    def test_tie_compares_full_sequence_not_tuple_length(self):
        encodings = [
            Encoding(1, "A", FULL, 10),
            Encoding(2, "B", FULL, 14),
            Encoding(3, "B", DELTA, 4, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("B",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=2,
        )
        # (2,) 单编码 14 字节；(1,3) 两编码也是 14 字节。
        # Python 字典序按首位编号比较：1 < 2，因此 (1,3) 更小，
        # 与两个序列的长度无关。
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.chosen_encoding_ids, (1, 3))


class InfeasibleTest(unittest.TestCase):
    def test_no_full_encoding_anywhere_is_infeasible(self):
        encodings = [
            Encoding(1, "A", DELTA, 5, parent="B"),
            Encoding(2, "B", DELTA, 5, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=5,
        )
        with self.assertRaises(InfeasiblePlanError):
            plan_packing(request)
        with self.assertRaises(InfeasiblePlanError):
            brute_force_plan(request)

    def test_dangling_delta_parent_skipped_when_full_exists(self):
        encodings = [
            Encoding(1, "A", FULL, 100),
            Encoding(2, "A", DELTA, 5, parent="GHOST"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=2,
        )
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.chosen_encoding_ids, (1,))

    def test_dangling_delta_without_alternative_is_infeasible(self):
        encodings = [Encoding(1, "A", DELTA, 5, parent="GHOST")]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=2,
        )
        with self.assertRaises(InfeasiblePlanError):
            plan_packing(request)

    def test_depth_limit_too_tight_for_all_chains(self):
        encodings = [
            Encoding(1, "A", FULL, 100),
            Encoding(2, "B", DELTA, 5, parent="A"),
            Encoding(3, "B", DELTA, 5, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("B",)),),
            selected_snapshot_ids=("s",),
            max_delta_depth=0,
        )
        with self.assertRaises(InfeasiblePlanError):
            plan_packing(request)


class SharingAndEmptyTest(unittest.TestCase):
    def test_shared_parent_billed_once_across_snapshots(self):
        encodings = [
            Encoding(1, "A", FULL, 100),
            Encoding(2, "B", DELTA, 10, parent="A"),
            Encoding(3, "C", DELTA, 10, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(
                Snapshot("s1", ("B",)),
                Snapshot("s2", ("C",)),
            ),
            selected_snapshot_ids=("s1", "s2"),
            max_delta_depth=2,
        )
        plan = assert_matches_bruteforce(self, request)
        # A 只装箱一次：100 + 10 + 10 = 120，而不是每个快照各付一次
        self.assertEqual(plan.chosen_encoding_ids, (1, 2, 3))
        self.assertEqual(plan.total_bytes, 120)
        self.assertEqual(
            verify_plan(plan, request), {"A": 0, "B": 1, "C": 1}
        )

    def test_empty_selection_yields_empty_closure(self):
        request = PlanRequest(
            encodings=[Encoding(1, "A", FULL, 100)],
            snapshots=(Snapshot("s", ("A",)),),
            selected_snapshot_ids=(),
            max_delta_depth=2,
        )
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.chosen_encoding_ids, ())
        self.assertEqual(plan.total_bytes, 0)
        self.assertEqual(plan.block_encoding, {})

    def test_empty_snapshot_blocks(self):
        request = PlanRequest(
            encodings=[Encoding(1, "A", FULL, 100)],
            snapshots=(Snapshot("empty", ()),),
            selected_snapshot_ids=("empty",),
            max_delta_depth=2,
        )
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.total_bytes, 0)
        self.assertEqual(plan.manifest, {"empty": ()})

    def test_zero_byte_encodings(self):
        encodings = [
            Encoding(1, "A", FULL, 0),
            Encoding(2, "B", FULL, 0),
            Encoding(3, "B", DELTA, 0, parent="A"),
        ]
        request = PlanRequest(
            encodings=encodings,
            snapshots=(Snapshot("s", ("A", "B")),),
            selected_snapshot_ids=("s",),
            max_delta_depth=1,
        )
        # 全部 0 字节，纯按编号序列决胜
        plan = assert_matches_bruteforce(self, request)
        self.assertEqual(plan.total_bytes, 0)
        self.assertEqual(plan.chosen_encoding_ids, (1, 2))


class ValidationTest(unittest.TestCase):
    def test_duplicate_encoding_id_rejected(self):
        with self.assertRaises(ValueError):
            PlanRequest(
                encodings=[
                    Encoding(1, "A", FULL, 1),
                    Encoding(1, "B", FULL, 1),
                ],
                snapshots=(Snapshot("s", ("A", "B")),),
                selected_snapshot_ids=("s",),
                max_delta_depth=1,
            )

    def test_unknown_snapshot_and_block_rejected(self):
        with self.assertRaises(ValueError):
            PlanRequest(
                encodings=[Encoding(1, "A", FULL, 1)],
                snapshots=(Snapshot("s", ("A",)),),
                selected_snapshot_ids=("nope",),
                max_delta_depth=1,
            )
        with self.assertRaises(ValueError):
            PlanRequest(
                encodings=[Encoding(1, "A", FULL, 1)],
                snapshots=(Snapshot("s", ("A", "X")),),
                selected_snapshot_ids=("s",),
                max_delta_depth=1,
            )

    def test_full_encoding_with_parent_rejected(self):
        with self.assertRaises(ValueError):
            Encoding(1, "A", FULL, 1, parent="B")


if __name__ == "__main__":
    unittest.main()
