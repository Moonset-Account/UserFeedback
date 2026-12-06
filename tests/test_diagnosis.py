"""不可安排诊断：冲突团、版本互斥、槽位容量组合、单台不可收、边界上限。"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from broadcast_planner import (
    BroadcastProblem,
    InfeasiblePlanError,
    TerminalSpec,
    VersionSpec,
    diagnose,
    plan_broadcast,
    solve,
)

V = lambda vid="v", **kw: VersionSpec(
    id=vid,
    header_len=kw.get("header_len", 8),
    slot_cost=kw.get("slot_cost", 16),
    tiers=tuple(kw.get("tiers", (64, 128, 256))),
    max_slots=kw.get("max_slots", 8),
)


class TestPacketLimitDiagnosis(unittest.TestCase):
    def test_conflict_triangle_plus_free_terminal_cap2(self):
        # 1/2/3 两两冲突（互斥三角），4 与谁都不冲突且版本通用
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2, 3, 4)],
            versions={"v": V()},
            conflict_pairs=[(1, 2), (1, 3), (2, 3)],
            max_packets=2,
        )
        result = solve(p)
        self.assertFalse(result.ok)
        d = result.diagnosis
        self.assertEqual(d.code, "packet_limit_exceeded")
        self.assertEqual(d.unreachable_terminals, ())  # 每台单独都可收
        self.assertEqual(d.obstruction_group, (1, 2, 3))
        self.assertEqual(d.obstruction_required_packets, 3)
        self.assertEqual(d.packet_limit, 2)
        self.assertEqual(d.minimum_packets, 3)  # 4 可搭进任意一个三角包
        self.assertEqual(d.forced_separation_clique, (1, 2, 3))
        self.assertEqual(len(d.forced_separation_reasons), 3)
        self.assertTrue(all(r["reason"] == "conflict_pair" for r in d.forced_separation_reasons))
        self.assertEqual(
            set(d.conflict_pairs_within),
            {(1, 2), (1, 3), (2, 3)},
        )
        # 见证分组只覆盖最小不可安排组 G={1,2,3}：三角拆成三个单包
        flat = sorted(x for part in d.witness_partition for x in part)
        self.assertEqual(flat, [1, 2, 3])
        self.assertEqual(len(d.witness_partition), 3)
        # 消息必须点名组别与原因
        self.assertIn("[1, 2, 3]", d.message)
        self.assertIn("3 个包", d.message)
        # 诊断可 JSON 序列化
        json.dumps(d.to_dict(), ensure_ascii=False)
        # 异常入口携带同一诊断
        with self.assertRaises(InfeasiblePlanError) as ctx:
            plan_broadcast(p)
        self.assertEqual(ctx.exception.diagnosis.code, d.code)

    def test_full_conflict_clique_cap_below_size(self):
        ids = tuple(range(1, 5))
        pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]]
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids],
            versions={"v": V()},
            conflict_pairs=pairs,
            max_packets=3,
        )
        d = diagnose(p)
        self.assertEqual(d.code, "packet_limit_exceeded")
        self.assertEqual(d.obstruction_group, ids)
        self.assertEqual(d.obstruction_required_packets, 4)
        self.assertEqual(d.forced_separation_clique, ids)

    def test_cap_equal_minimum_packets_is_feasible_boundary(self):
        ids = (1, 2, 3)
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids],
            versions={"v": V()},
            conflict_pairs=[(1, 2), (1, 3), (2, 3)],
            max_packets=3,  # 恰好等于三角所需包数
        )
        result = solve(p)
        self.assertTrue(result.ok, msg=result.diagnosis.message if result.diagnosis else "")
        self.assertEqual(result.plan.packet_count, 3)
        d = diagnose(p)
        self.assertEqual(d.code, "feasible")
        self.assertTrue(d.feasible)
        self.assertEqual(d.minimum_packets, 3)

    def test_version_disjoint_pair_cap1_names_pair(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["va"]), TerminalSpec(2, ["vb"])],
            versions={
                "va": V("va", header_len=0, slot_cost=1, tiers=(16,), max_slots=4),
                "vb": V("vb", header_len=0, slot_cost=1, tiers=(16,), max_slots=4),
            },
            max_packets=1,
        )
        d = diagnose(p)
        self.assertEqual(d.code, "packet_limit_exceeded")
        self.assertEqual(d.obstruction_group, (1, 2))
        self.assertEqual(d.obstruction_required_packets, 2)
        self.assertEqual(d.forced_separation_clique, (1, 2))
        self.assertEqual(d.forced_separation_reasons[0]["reason"], "no_common_version")

    def test_slot_capacity_group_obstruction_without_pair_conflict(self):
        # 三台都支持同一版本，但 max_slots=2：任意两两可同包，三台必须拆成 2 包
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2, 3)],
            versions={"v": V(header_len=0, slot_cost=1, tiers=(16, 64), max_slots=2)},
            max_packets=1,
        )
        d = diagnose(p)
        self.assertEqual(d.code, "packet_limit_exceeded")
        self.assertEqual(d.obstruction_group, (1, 2, 3))
        self.assertEqual(d.obstruction_required_packets, 2)
        # 两两都能同包 -> 分离图没有边；最大团退化为单个终端，且无 pair 原因
        self.assertEqual(d.forced_separation_clique, (1,))
        self.assertEqual(d.forced_separation_reasons, ())
        self.assertIn("见证分组", d.message)
        witness_sizes = sorted(len(part) for part in d.witness_partition)
        self.assertEqual(witness_sizes, [1, 2])

    def test_minimal_obstruction_is_smallest_group_not_whole_team(self):
        # 仅 {1,2} 冲突；cap=1 时最小不可安排组就是 (1,2)，与 3、4 无关
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2, 3, 4)],
            versions={"v": V()},
            conflict_pairs=[(1, 2)],
            max_packets=1,
        )
        d = diagnose(p)
        self.assertEqual(d.obstruction_group, (1, 2))
        self.assertEqual(d.obstruction_required_packets, 2)

    def test_every_terminal_alone_is_receivable_in_limit_failure(self):
        # 题面条件：“某台单独可收但全部终端无法在给定包数上限内安排”
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (5, 6, 7)],
            versions={"v": V(header_len=0, slot_cost=10, tiers=(20, 100), max_slots=8)},
            conflict_pairs=[(5, 6), (6, 7), (5, 7)],
            max_packets=2,
        )
        for tid in (5, 6, 7):
            singleton = BroadcastProblem(
                terminals=[TerminalSpec(tid, ["v"])],
                versions=p.versions,
                max_packets=1,
            )
            self.assertTrue(solve(singleton).ok, msg=f"终端 {tid} 应能单独收包")
        d = diagnose(p)
        self.assertEqual(d.code, "packet_limit_exceeded")
        self.assertEqual(d.unreachable_terminals, ())


class TestNoSingleton(unittest.TestCase):
    def test_terminal_with_unfittable_tier_is_unreachable(self):
        # 单接收者需要 1000+20=1020，最大档只有 64
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"]), TerminalSpec(2, ["v"])],
            versions={"v": VersionSpec("v", 1000, 20, (64, 128), max_slots=4)},
        )
        result = solve(p)
        self.assertFalse(result.ok)
        d = result.diagnosis
        self.assertEqual(d.code, "no_singleton")
        self.assertEqual(d.obstruction_group, (1, 2))
        self.assertIn("单独", d.message)
        reasons = d.details["terminal_reasons"]
        self.assertEqual(len(reasons), 2)
        self.assertTrue(all(r["reason"] == "no_tier_fits_singleton" for r in reasons))
        with self.assertRaises(InfeasiblePlanError):
            plan_broadcast(p)

    def test_terminal_without_any_registered_version(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, []), TerminalSpec(2, ["v"])],
            versions={"v": V()},
        )
        d = diagnose(p)
        self.assertEqual(d.code, "no_singleton")
        self.assertEqual(d.unreachable_terminals, (1,))
        self.assertEqual(d.details["terminal_reasons"][0]["reason"], "no_supported_version")


class TestDiagnoseFeasible(unittest.TestCase):
    def test_diagnose_reports_feasible_with_minimum_packets(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in (1, 2, 3)],
            versions={"v": V()},
            conflict_pairs=[(1, 2)],
        )
        d = diagnose(p)
        self.assertEqual(d.code, "feasible")
        self.assertTrue(d.feasible)
        self.assertEqual(d.minimum_packets, 2)  # {1} 与 {2,3}
        self.assertEqual(len(d.witness_partition), 2)


if __name__ == "__main__":
    unittest.main()
