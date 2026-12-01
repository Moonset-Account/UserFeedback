"""基础分配: 确定性选号、两方同编号、批次承诺核对、自动规划。"""

import unittest

from prepmats.exceptions import CommitmentMismatchError, WorkbenchError
from prepmats.store import BatchCommitment, MaterialRange, PartyStore

from tests._builders import (
    PARTIES,
    make_stores,
    make_workbench,
    simple_graph,
)


class TestBasicAllocation(unittest.TestCase):
    def test_reserve_picks_minimum_common_id(self):
        bench, stores = make_workbench(simple_graph())
        mid = bench.reserve("m1")
        self.assertEqual(mid, 1)
        # 两方都持有同编号材料且都进入 RESERVED。
        for store in stores:
            self.assertEqual(store.state_of(1).value, "reserved")
            self.assertEqual(store.bindings[1], "m1")

    def test_sequential_reserves_use_distinct_materials(self):
        bench, _ = make_workbench(simple_graph())
        self.assertEqual(bench.reserve("m1"), 1)
        self.assertEqual(bench.reserve("m2"), 2)
        self.assertEqual(bench.reserve("m3"), 3)

    def test_explicit_binding(self):
        bench, stores = make_workbench(simple_graph())
        bench.reserve("m1", material_id=7)
        for store in stores:
            self.assertEqual(store.state_of(7).value, "reserved")
            self.assertTrue(store.state_of(1).value == "available")

    def test_reserve_plan_covers_all_active(self):
        bench, _ = make_workbench(simple_graph())
        plan = bench.reserve_plan()
        self.assertEqual(plan, {"m1": 1, "m2": 2, "m3": 3})
        # 再次规划是幂等的。
        self.assertEqual(bench.reserve_plan(), plan)

    def test_material_must_be_held_by_all_parties(self):
        # P1 持有 1..20, P2 只持有 5..20: 1..4 不是共同材料。
        ranges_p1 = [MaterialRange(1, 20, "B1")]
        ranges_p2 = [MaterialRange(5, 20, "B1")]
        comm = [BatchCommitment("B1", 1, 20, "c")]
        s1 = PartyStore("P1", ranges_p1, comm)
        s2 = PartyStore("P2", ranges_p2, comm)
        from prepmats.engine import Workbench

        bench = Workbench(simple_graph(), [s1, s2])
        self.assertEqual(bench.allocator.eligible_materials(), list(range(5, 21)))
        self.assertEqual(bench.reserve("m1"), 5)

    def test_commitment_mismatch_rejected(self):
        # 区间引用了未登记的批次。
        with self.assertRaises(CommitmentMismatchError):
            PartyStore("P1", [MaterialRange(1, 5, "BX")], [])

    def test_range_outside_commitment_rejected(self):
        comm = [BatchCommitment("B1", 1, 5, "c")]
        with self.assertRaises(CommitmentMismatchError):
            PartyStore("P1", [MaterialRange(1, 6, "B1")], comm)

    def test_overlapping_ranges_rejected(self):
        comm = [BatchCommitment("B1", 1, 20, "c")]
        with self.assertRaises(CommitmentMismatchError):
            PartyStore(
                "P1",
                [MaterialRange(1, 10, "B1"), MaterialRange(8, 20, "B1")],
                comm,
            )

    def test_exhaustion_raises(self):
        # 每个活跃实例都要独立材料, 材料不够时明确报错。
        tiny = [MaterialRange(1, 2, "B1")]
        comm = [BatchCommitment("B1", 1, 2, "c")]
        stores = [PartyStore(p, tiny, comm) for p in PARTIES]
        from prepmats.engine import Workbench

        bench = Workbench(simple_graph(), stores)
        bench.reserve("m1")
        bench.reserve("m2")
        with self.assertRaises(WorkbenchError):
            bench.reserve("m3")

    def test_status_buckets(self):
        bench, _ = make_workbench(simple_graph())
        bench.reserve("m1")
        status = bench.status("P1")
        self.assertEqual(status.reserved, [1])
        self.assertEqual(status.available, list(range(2, 21)))
        self.assertEqual(status.locked, [])
        self.assertEqual(status.consumed, [])
        self.assertEqual(status.occupied, [1])
        self.assertEqual(status.bindings, {1: "m1"})


if __name__ == "__main__":
    unittest.main()
