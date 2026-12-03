"""优化目标：总优先权最大化优先于转换槽最小化；资源交错竞争。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rwa_planner import (
    RESOURCE_CONTENTION,
    Network,
    Request,
    plan,
)


class PriorityMaximizationTest(unittest.TestCase):
    def test_combined_priority_beats_single_high(self):
        # a(10) 与 b(6)、c(6) 分别冲突，b 与 c 兼容：应接入 b+c (12 > 10)
        net = Network((0,))
        net.add_link("P", "Q")
        net.add_link("Q", "R")
        reqs = [
            Request("a", "P", "R", 10, (("P", "Q", "R"),)),
            Request("b", "P", "Q", 6, (("P", "Q"),)),
            Request("c", "Q", "R", 6, (("Q", "R"),)),
        ]
        res = plan(net, reqs)
        self.assertEqual(set(res.admitted), {"b", "c"})
        self.assertEqual(dict(res.rejected), {"a": RESOURCE_CONTENTION})
        self.assertEqual(res.total_priority, 12)

    def test_same_wavelength_same_direction_conflict(self):
        # 两条申请共用一段光纤，单波长：只能接入一路
        net = Network((0,))
        net.add_link("A", "B")
        reqs = [
            Request("r1", "A", "B", 4, (("A", "B"),)),
            Request("r2", "A", "B", 7, (("A", "B"),)),
        ]
        res = plan(net, reqs)
        self.assertEqual(set(res.admitted), {"r2"})
        self.assertEqual(dict(res.rejected), {"r1": RESOURCE_CONTENTION})
        self.assertEqual(res.total_priority, 7)

    def test_opposite_directions_do_not_conflict(self):
        # 占用按方向隔离：A->B 与 B->A 是不同光纤段
        net = Network((0,))
        net.add_link("A", "B", bidirectional=True)
        reqs = [
            Request("r1", "A", "B", 4, (("A", "B"),)),
            Request("r2", "B", "A", 4, (("B", "A"),)),
        ]
        res = plan(net, reqs)
        self.assertEqual(set(res.admitted), {"r1", "r2"})
        self.assertEqual(res.admitted["r1"].wavelengths, (0,))
        self.assertEqual(res.admitted["r2"].wavelengths, (0,))


class SlotMinimizationTest(unittest.TestCase):
    def test_prefers_zero_slot_path(self):
        # 同一申请两条候选路径：一条无需转换，一条需要；优先权相同应选零槽方案
        net = Network((0, 1))
        for u, v in [("A", "B"), ("B", "C"), ("A", "D"), ("D", "C")]:
            net.add_link(u, v)
        net.add_existing(["A", "D"], 0)
        net.add_existing(["D", "C"], 1)
        net.add_converter("D", [(1, 0)], 3)
        req = Request("r1", "A", "C", 5, (("A", "B", "C"), ("A", "D", "C")))
        res = plan(net, [req])
        lp = res.admitted["r1"]
        self.assertEqual(lp.path, ("A", "B", "C"))
        self.assertEqual(lp.wavelengths, (0, 0))
        self.assertEqual(res.total_slots, 0)

    def test_priority_dominates_slots(self):
        # 接入两条需要 1 次转换（总优先权 10），优于只接一条零槽（优先权 5）
        net = Network((0, 1))
        for u, v in [("A", "B"), ("B", "C"), ("A", "D"), ("D", "C")]:
            net.add_link(u, v)
        net.add_existing(["A", "B"], 1)
        net.add_existing(["A", "D"], 1)
        net.add_existing(["D", "C"], 0)
        net.add_converter("D", [(0, 1)], 1)
        reqs = [
            Request("r1", "A", "C", 5, (("A", "B", "C"),)),
            Request("r2", "A", "C", 5, (("A", "B", "C"), ("A", "D", "C"))),
        ]
        res = plan(net, reqs)
        self.assertEqual(set(res.admitted), {"r1", "r2"})
        self.assertEqual(res.total_priority, 10)
        self.assertEqual(res.total_slots, 1)
        self.assertEqual(res.admitted["r1"].wavelengths, (0, 0))
        lp2 = res.admitted["r2"]
        self.assertEqual(lp2.path, ("A", "D", "C"))
        self.assertEqual(lp2.wavelengths, (0, 1))  # 在 D 做 (0,1) 转换
        self.assertEqual(dict(res.slot_usage), {"D": 1})

    def test_interleaved_paths_share_link_and_node(self):
        # 交错情形：三条申请的候选路径在多段光纤上交错竞争
        net = Network((0, 1))
        for u, v in [("S", "X"), ("X", "Y"), ("Y", "T"), ("X", "Z"), ("Z", "T")]:
            net.add_link(u, v)
        # 已有占用：X-Y/Y-T 只剩波长 0，X-Z 只剩波长 1
        net.add_existing(["X", "Y", "T"], 1)
        net.add_existing(["X", "Z"], 0)
        net.add_converter("Z", [(1, 0)], 1)
        reqs = [
            Request("r1", "S", "T", 8, (("S", "X", "Y", "T"),)),
            Request("r2", "S", "T", 7, (("S", "X", "Z", "T"),)),
            Request("r3", "X", "T", 6, (("X", "Y", "T"), ("X", "Z", "T"))),
        ]
        res = plan(net, reqs)
        # r1 被已有占用逼到 (0,0,0)；r2 在 S-X 与 r1 交错后用 (1,1,1)；
        # r3 走 X-Y-T 与 r1 冲突、走 X-Z-T 与 r2 冲突，只能放弃。
        # {r1,r2}=15 优于 {r1,r3}=14、{r2,r3}=13。
        self.assertEqual(set(res.admitted), {"r1", "r2"})
        self.assertEqual(res.total_priority, 15)
        self.assertEqual(res.total_slots, 0)
        self.assertEqual(res.admitted["r1"].wavelengths, (0, 0, 0))
        self.assertEqual(res.admitted["r2"].wavelengths, (1, 1, 1))
        self.assertEqual(dict(res.rejected), {"r3": RESOURCE_CONTENTION})


class DeterminismTest(unittest.TestCase):
    def test_result_independent_of_input_order_and_repeatable(self):
        net = Network((0, 1))
        for u, v in [("A", "B"), ("B", "C"), ("A", "D"), ("D", "C")]:
            net.add_link(u, v)
        net.add_existing(["A", "D"], 0)
        net.add_existing(["D", "C"], 1)
        net.add_converter("D", [(1, 0)], 1)
        reqs = [
            Request("r1", "A", "C", 5, (("A", "B", "C"), ("A", "D", "C"))),
            Request("r2", "A", "C", 5, (("A", "D", "C"), ("A", "B", "C"))),
        ]
        first = plan(net, reqs)
        again = plan(net, list(reversed(reqs)))
        third = plan(net, reqs)
        self.assertEqual(first, again)
        self.assertEqual(first, third)
        self.assertEqual(first.total_priority, 10)


if __name__ == "__main__":
    unittest.main()
