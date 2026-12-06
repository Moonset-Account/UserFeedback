"""正常场景、档位边界与交错约束的精确断言。

这些用例的期望值均按题面成本公式手工计算；更广泛的随机实例由
test_oracle_random.py 用独立暴力枚举交叉验证。
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broadcast_planner import (
    BroadcastProblem,
    InfeasiblePlanError,
    TerminalSpec,
    VersionSpec,
    plan_broadcast,
    solve,
)


def v(vid, header, slot, tiers, max_slots=16):
    return VersionSpec(vid, header, slot, tuple(tiers), max_slots)


class TestBasicPlanning(unittest.TestCase):
    def test_single_terminal_pads_to_shortest_tier(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(7, ["v"])],
            versions={"v": v("v", 10, 20, [64, 128], max_slots=4)},
        )
        plan = plan_broadcast(p)
        self.assertEqual(plan.total_bytes, 64)
        self.assertEqual(plan.packet_count, 1)
        self.assertEqual(plan.canonical_assignment, (0,))
        self.assertEqual(len(plan.packets), 1)
        pkt = plan.packets[0]
        self.assertEqual(pkt.members, (7,))
        self.assertEqual(pkt.raw_length, 30)  # 10 + 20*1
        self.assertEqual(pkt.tier, 64)
        self.assertEqual(pkt.wire_bytes, 64)

    def test_all_terminals_share_one_packet(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2, 3)],
            versions={"v": v("v", 16, 32, [64, 128, 256], max_slots=8)},
        )
        plan = plan_broadcast(p)
        # need = 16 + 32*3 = 112 -> 最短档 128
        self.assertEqual(plan.total_bytes, 128)
        self.assertEqual(plan.packet_count, 1)
        self.assertEqual(plan.packets[0].members, (1, 2, 3))
        self.assertEqual(plan.canonical_assignment, (0, 0, 0))

    def test_exact_tier_boundary(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2)],
            versions={"v": v("v", 0, 10, [10, 20, 40, 80], max_slots=10)},
        )
        pkt = plan_broadcast(p).packets[0]
        self.assertEqual(pkt.raw_length, 20)
        self.assertEqual(pkt.tier, 20)
        self.assertEqual(pkt.wire_bytes, 20)

    def test_chooses_cheapest_supported_version_for_block(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["a", "b"]), TerminalSpec(2, ["a", "b"])],
            versions={
                # 2 人需要 20 -> 档 32
                "a": v("a", 0, 10, [32, 64, 128], max_slots=8),
                # 2 人需要 70 -> 档 128
                "b": v("b", 50, 10, [64, 128], max_slots=8),
            },
        )
        plan = plan_broadcast(p)
        self.assertEqual(plan.total_bytes, 32)
        self.assertEqual(plan.packets[0].version, "a")

    def test_conflict_pair_forces_two_packets_and_sums_bytes(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"]), TerminalSpec(2, ["v"])],
            versions={"v": v("v", 0, 10, [16, 64], max_slots=4)},
            conflict_pairs=[(1, 2)],
        )
        result = solve(p)
        self.assertTrue(result.ok)
        plan = result.plan
        self.assertEqual(plan.packet_count, 2)
        self.assertEqual(plan.total_bytes, 32)  # 16 + 16
        self.assertEqual([pk.members for pk in plan.packets], [(1,), (2,)])
        self.assertEqual(plan.canonical_assignment, (0, 1))

    def test_disjoint_version_support_forces_split(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["va"]), TerminalSpec(2, ["vb"])],
            versions={
                "va": v("va", 0, 1, [16], max_slots=4),
                "vb": v("vb", 0, 1, [16], max_slots=4),
            },
        )
        plan = plan_broadcast(p)
        self.assertEqual(plan.packet_count, 2)
        self.assertEqual(plan.total_bytes, 32)
        self.assertEqual([pk.version for pk in plan.packets], ["va", "vb"])

    def test_max_slots_forces_split(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2, 3)],
            versions={"v": v("v", 0, 1, [16, 64], max_slots=2)},
            max_packets=2,
        )
        plan = plan_broadcast(p)
        # 只能 2+1：两块都落在 16 档
        self.assertEqual(plan.packet_count, 2)
        self.assertEqual(plan.total_bytes, 32)
        sizes = sorted(pk.recipient_count for pk in plan.packets)
        self.assertEqual(sizes, [1, 2])

    def test_empty_terminal_set_yields_empty_plan(self):
        p = BroadcastProblem(terminals=[], versions={"v": v("v", 1, 1, [8], 1)})
        plan = plan_broadcast(p)
        self.assertEqual(plan.total_bytes, 0)
        self.assertEqual(plan.packet_count, 0)
        self.assertEqual(plan.packets, ())
        self.assertEqual(plan.canonical_assignment, ())

    def test_plan_dict_is_json_serializable(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"])],
            versions={"v": v("v", 0, 10, [16, 32], 4)},
        )
        data = plan_broadcast(p).to_dict()
        again = json.loads(json.dumps(data, ensure_ascii=False))
        self.assertEqual(again["total_bytes"], 16)


class TestInterleavedScenario(unittest.TestCase):
    """编号有间隔、版本支持交错、冲突边跨版本组的综合场景。"""

    def _problem(self, cap=None, tie_break="assignment"):
        return BroadcastProblem(
            terminals=[
                TerminalSpec(10, ["va", "vb"]),
                TerminalSpec(20, ["va"]),
                TerminalSpec(30, ["vb"]),
                TerminalSpec(40, ["va", "vb"]),
            ],
            versions={
                "va": v("va", 8, 16, [64, 128, 256], max_slots=8),
                "vb": v("vb", 32, 8, [128, 256, 512], max_slots=12),
            },
            conflict_pairs=[(10, 30), (20, 40)],
            max_packets=cap,
            tie_break=tie_break,
        )

    def test_interleaved_optimal_partition_exact(self):
        plan = plan_broadcast(self._problem())
        # 唯一最优：{10,20}@va=64 与 {30,40}@vb=128，合计 192 / 2 包
        self.assertEqual(plan.total_bytes, 192)
        self.assertEqual(plan.packet_count, 2)
        self.assertEqual(plan.canonical_assignment, (0, 0, 1, 1))
        self.assertEqual(
            [(pk.version, pk.members, pk.wire_bytes) for pk in plan.packets],
            [("va", (10, 20), 64), ("vb", (30, 40), 128)],
        )

    def test_cap_two_is_exactly_enough(self):
        result = solve(self._problem(cap=2))
        self.assertTrue(result.ok, msg=result.diagnosis.message if result.diagnosis else "")
        self.assertEqual(result.plan.total_bytes, 192)

    def test_cap_one_is_infeasible_and_error_carries_diagnosis(self):
        result = solve(self._problem(cap=1))
        self.assertFalse(result.ok)
        self.assertIsNone(result.plan)
        diag = result.diagnosis
        self.assertEqual(diag.code, "packet_limit_exceeded")
        # 最小不可安排组是冲突跨组对 {10,30}
        self.assertEqual(diag.obstruction_group, (10, 30))
        self.assertEqual(diag.obstruction_required_packets, 2)
        self.assertEqual(diag.forced_separation_clique, (10, 30))
        # 直接抛异常的入口也携带同一诊断
        with self.assertRaises(InfeasiblePlanError) as ctx:
            plan_broadcast(self._problem(cap=1))
        self.assertEqual(ctx.exception.diagnosis.code, "packet_limit_exceeded")


if __name__ == "__main__":
    unittest.main()
