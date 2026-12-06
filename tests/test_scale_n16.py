"""上限 16 台的规模、性能与边界测试（本地合成数据）。

正确性的穷举证据在 test_oracle_random.py（n<=9 与暴力枚举逐分量对比）；
本文件聚焦题面允许的最大班组 16 台、最坏形状的运行时间，以及可手算
或用独立“按块大小 DP”核对的大例。
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broadcast_planner import BroadcastProblem, TerminalSpec, VersionSpec, solve
from test_oracle_random import assert_plan_meets_spec  # 复用规格校验


def ids_16():
    return tuple(range(1, 17))


class TestScaleN16(unittest.TestCase):
    def test_exactly_16_single_packet_known_answer(self):
        # 唯一档 256 且 max_slots=16：1..16 人的任意包都发 256 字节，
        # 因此总字节 = 256 * 包数，最少包数（1）即全局最优。
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids_16()],
            versions={"v": VersionSpec("v", 0, 10, (256,), max_slots=16)},
        )
        t0 = time.perf_counter()
        result = solve(p)
        elapsed = time.perf_counter() - t0
        self.assertTrue(result.ok, msg=result.diagnosis.message if result.diagnosis else "")
        plan = result.plan
        self.assertEqual((plan.total_bytes, plan.packet_count), (256, 1))
        self.assertEqual(plan.packets[0].members, ids_16())
        self.assertEqual(plan.packets[0].raw_length, 160)  # 10*16
        assert_plan_meets_spec(self, p, plan)
        print(f"\n[n=16 单档单包] 耗时 {elapsed:.2f}s")
        self.assertLess(elapsed, 30.0)

    def test_multitier_n16_finds_cheap_split_hand_verified(self):
        # tiers=[64,128,256,512], H=0,c=10：
        #   c(k)=64 for k<=6；128 for 7<=k<=12；256 for 13<=k<=16。
        # 16 台、2 包且总成本 192 的人数组合有 4+12 / 5+11 / 6+10
        # （64+128），优于单包 256 与 6+6+4 的 3 包 192（同字节包数更多）。
        # 默认 assignment 裁决下，含编号 1 的首包应尽量覆盖小编号前缀，
        # 故规范最优为 {1..12}@128 + {13..16}@64。
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids_16()],
            versions={"v": VersionSpec("v", 0, 10, (64, 128, 256, 512), max_slots=16)},
        )
        result = solve(p)
        self.assertTrue(result.ok)
        plan = result.plan
        self.assertEqual(plan.total_bytes, 192)
        self.assertEqual(plan.packet_count, 2)
        self.assertEqual(
            [pk.members for pk in plan.packets],
            [tuple(range(1, 13)), tuple(range(13, 17))],
        )
        self.assertEqual(
            plan.canonical_assignment, (0,) * 12 + (1,) * 4
        )
        assert_plan_meets_spec(self, p, plan)

    def test_16_clique_cap16_all_singletons(self):
        ids = ids_16()
        pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]]
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids],
            versions={"v": VersionSpec("v", 0, 10, (20, 100), max_slots=16)},
            conflict_pairs=pairs,
            max_packets=16,
        )
        result = solve(p)
        self.assertTrue(result.ok)
        plan = result.plan
        # 每台单包 need10 -> 档 20；16 包合计 320
        self.assertEqual(plan.packet_count, 16)
        self.assertEqual(plan.total_bytes, 320)
        self.assertEqual(plan.canonical_assignment, tuple(range(16)))
        assert_plan_meets_spec(self, p, plan)

    def test_16_clique_cap15_diagnosis_names_whole_clique(self):
        ids = ids_16()
        pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]]
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids],
            versions={"v": VersionSpec("v", 0, 10, (20, 100), max_slots=16)},
            conflict_pairs=pairs,
            max_packets=15,
        )
        t0 = time.perf_counter()
        result = solve(p)
        elapsed = time.perf_counter() - t0
        self.assertFalse(result.ok)
        d = result.diagnosis
        self.assertEqual(d.code, "packet_limit_exceeded")
        self.assertEqual(d.obstruction_group, ids)
        self.assertEqual(d.obstruction_required_packets, 16)
        self.assertEqual(len(d.forced_separation_clique), 16)
        print(f"\n[n=16 互斥团诊断] 耗时 {elapsed:.2f}s")
        self.assertLess(elapsed, 30.0)

    def test_tier_jump_capped15_known_optimum_is_one_big_packet(self):
        # H=25,c=10,tiers=[40,1024]：
        #   单台 need35 -> 40；任意 >=2 人 need>=45 -> 1024（16 人 need185 仍 <=1024）
        # cap=15 排除 16 个单包（640）；任何含 >=2 人块的方案至少 1024，
        # 而 16 人合一个包恰为 1024/1 包，是上限内全局最优。
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids_16()],
            versions={"v": VersionSpec("v", 25, 10, (40, 1024), max_slots=16)},
            max_packets=15,
        )
        t0 = time.perf_counter()
        result = solve(p)
        elapsed = time.perf_counter() - t0
        self.assertTrue(result.ok, msg=result.diagnosis.message if result.diagnosis else "")
        plan = result.plan
        self.assertEqual((plan.total_bytes, plan.packet_count), (1024, 1))
        self.assertEqual(plan.packets[0].members, ids_16())
        assert_plan_meets_spec(self, p, plan)
        print(f"\n[n=16 档位跳变 cap15] 耗时 {elapsed:.2f}s")
        self.assertLess(elapsed, 30.0)

    def test_symmetric_n16_matches_independent_size_dp(self):
        spec = VersionSpec("v", 16, 32, (64, 128, 256, 512, 1024, 2048), max_slots=16)
        p = BroadcastProblem(
            terminals=[TerminalSpec(i, ["v"]) for i in ids_16()],
            versions={"v": spec},
        )
        t0 = time.perf_counter()
        result = solve(p)
        elapsed = time.perf_counter() - t0
        self.assertTrue(result.ok)
        plan = result.plan

        # 独立的“按块大小”DP：块成本只依赖人数；先最小字节，再最小包数
        c = [0] + [spec.fitted_tier(k) for k in range(1, 17)]
        inf = 10**18
        cost_dp = [inf] * 17
        count_dp = [inf] * 17
        cost_dp[0] = 0
        count_dp[0] = 0
        for m in range(1, 17):
            for s in range(1, m + 1):
                if cost_dp[m - s] >= inf:
                    continue
                cand_cost = cost_dp[m - s] + c[s]
                cand_count = count_dp[m - s] + 1
                if cand_cost < cost_dp[m] or (
                    cand_cost == cost_dp[m] and cand_count < count_dp[m]
                ):
                    cost_dp[m] = cand_cost
                    count_dp[m] = cand_count
        self.assertEqual(plan.total_bytes, cost_dp[16])
        self.assertEqual(plan.packet_count, count_dp[16])
        assert_plan_meets_spec(self, p, plan)
        print(f"\n[n=16 对称档 DP 对照] 库耗时 {elapsed:.2f}s；"
              f"独立 size-DP 最优 bytes={cost_dp[16]} packets={count_dp[16]}；"
              f"库方案 bytes={plan.total_bytes} packets={plan.packet_count}")
        self.assertLess(elapsed, 30.0)


if __name__ == "__main__":
    unittest.main()
