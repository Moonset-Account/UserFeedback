"""波长连续性与转换器约束：逐段有空但端到端不可用、有向转换对、槽数上限。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rwa_planner import (
    NO_FEASIBLE_PATH,
    RESOURCE_CONTENTION,
    Network,
    Request,
    plan,
)


def blocked_chain(with_converter=None):
    """A->B 只剩波长 1，B->C 只剩波长 0：每段各自有空波长。"""
    net = Network((0, 1))
    net.add_link("A", "B")
    net.add_link("B", "C")
    net.add_existing(["A", "B"], 0)
    net.add_existing(["B", "C"], 1)
    if with_converter is not None:
        pairs, slots = with_converter
        net.add_converter("B", pairs, slots)
    return net


REQ = Request("r1", "A", "C", 5, (("A", "B", "C"),))


class ContinuityTest(unittest.TestCase):
    def test_segmentwise_free_but_end_to_end_blocked(self):
        # 题面要求的关键边界：每段分别都有空波长，端到端仍不可用
        net = blocked_chain()
        self.assertEqual(net.free_wavelengths("A", "B"), (1,))
        self.assertEqual(net.free_wavelengths("B", "C"), (0,))
        res = plan(net, [REQ])
        self.assertEqual(dict(res.admitted), {})
        self.assertEqual(dict(res.rejected), {"r1": NO_FEASIBLE_PATH})
        self.assertEqual(res.total_priority, 0)

    def test_converter_enables_admission(self):
        net = blocked_chain(with_converter=([(1, 0)], 1))
        res = plan(net, [REQ])
        lp = res.admitted["r1"]
        self.assertEqual(lp.wavelengths, (1, 0))
        self.assertEqual(lp.conversions, {"B": (1, 0)})
        self.assertEqual(res.total_priority, 5)
        self.assertEqual(res.total_slots, 1)
        self.assertEqual(dict(res.slot_usage), {"B": 1})

    def test_directed_pair_not_reversible(self):
        # 清单只有 (0,1)，而需求是 (1,0)：有向对不可反向使用
        net = blocked_chain(with_converter=([(0, 1)], 5))
        res = plan(net, [REQ])
        self.assertEqual(dict(res.admitted), {})
        self.assertEqual(dict(res.rejected), {"r1": NO_FEASIBLE_PATH})

    def test_zero_slots_blocks_conversion(self):
        net = blocked_chain(with_converter=([(1, 0)], 0))
        res = plan(net, [REQ])
        self.assertEqual(dict(res.admitted), {})

    def test_used_slots_reduce_capacity(self):
        # 已有业务占掉了唯一的槽
        net = blocked_chain()
        net.add_converter("B", [(1, 0)], 1, used_slots=1)
        res = plan(net, [REQ])
        self.assertEqual(dict(res.admitted), {})


class ConverterSlotContentionTest(unittest.TestCase):
    def test_slot_capacity_limits_conversions(self):
        # 两条申请都必须在节点 B 做一次 (1,0) 转换，但整站只有 1 个槽
        net = Network((0, 1))
        for u, v in [("A", "B"), ("B", "C"), ("D", "B"), ("B", "E")]:
            net.add_link(u, v)
        net.add_existing(["A", "B"], 0)
        net.add_existing(["B", "C"], 1)
        net.add_existing(["D", "B"], 0)
        net.add_existing(["B", "E"], 1)
        net.add_converter("B", [(1, 0)], 1)
        reqs = [
            Request("r1", "A", "C", 5, (("A", "B", "C"),)),
            Request("r2", "D", "E", 3, (("D", "B", "E"),)),
        ]
        res = plan(net, reqs)
        self.assertEqual(set(res.admitted), {"r1"})  # 优先权高者获得唯一的槽
        self.assertEqual(res.admitted["r1"].wavelengths, (1, 0))
        self.assertEqual(dict(res.rejected), {"r2": RESOURCE_CONTENTION})
        self.assertEqual(res.total_priority, 5)
        self.assertEqual(res.total_slots, 1)
        self.assertEqual(dict(res.slot_usage), {"B": 1})


if __name__ == "__main__":
    unittest.main()
