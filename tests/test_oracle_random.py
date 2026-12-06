"""确定性随机合成实例：库的精确结果必须与独立暴力枚举完全一致。

覆盖：随机编号间隔、随机版本参数（含档位边界/槽位上限）、随机支持
交集（含空登记）、随机冲突边、随机包数上限（含 None）以及两种
编号序裁决模式。固定随机种子，可重复。
"""

import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, TESTS)

from broadcast_planner import (  # noqa: E402
    BroadcastProblem,
    TerminalSpec,
    VersionSpec,
    solve,
)
from oracle import (  # noqa: E402
    build_oracle_block_cost,
    brute_force_optimum,
    min_packet_count,
)

SEED = 20261207
N_CASES = 200


def make_case(rng: random.Random, n_max: int = 9):
    n = rng.randint(1, n_max)
    ids = tuple(sorted(rng.sample(range(1, 80), n)))

    m = rng.randint(1, 3)
    vids = [f"v{j}" for j in range(m)]
    tier_pool = [8, 10, 16, 20, 32, 40, 48, 64, 80, 96, 128, 160, 192, 256, 384, 512, 1024]
    versions = {}
    for vid in vids:
        tiers = tuple(sorted(rng.sample(tier_pool, rng.randint(1, 5))))
        versions[vid] = VersionSpec(
            id=vid,
            header_len=rng.choice([0, 0, 4, 8, 16, 24, 32, 48, 80]),
            slot_cost=rng.choice([0, 1, 2, 4, 8, 10, 16, 20, 32, 40]),
            tiers=tiers,
            max_slots=rng.randint(1, n + 2),
        )

    supported = []
    terminals = []
    for tid in ids:
        if rng.random() < 0.10:
            sups: list[str] = []  # 空登记 -> 单独不可收
        else:
            k = rng.randint(1, m)
            sups = rng.sample(vids, k)
        supported.append(sups)
        terminals.append(TerminalSpec(id=tid, supported_versions=sups))

    pairs = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if rng.random() < 0.18:
                pairs.append((a, b))

    cap_choice = rng.choice([None, None, 1, 2, 3, n, rng.randint(1, max(1, n))])
    mode = rng.choice(["assignment", "blocks"])
    problem = BroadcastProblem(
        terminals=terminals,
        versions=versions,
        conflict_pairs=pairs,
        max_packets=cap_choice,
        tie_break=mode,
    )
    return ids, versions, supported, pairs, cap_choice, mode, problem


def assert_plan_meets_spec(testcase: unittest.TestCase, problem: BroadcastProblem, plan):
    ids = [t.id for t in problem.terminals]
    versions = problem.versions
    # 每台恰好一次
    flat = [tid for pk in plan.packets for tid in pk.members]
    testcase.assertEqual(sorted(flat), sorted(ids))
    testcase.assertEqual(len(flat), len(set(flat)))
    # 规范顺序
    mins = [pk.members[0] for pk in plan.packets]
    testcase.assertEqual(mins, sorted(mins))
    for pk in plan.packets:
        testcase.assertEqual(pk.members, tuple(sorted(pk.members)))
        spec = versions[pk.version]
        sups = {t.id: set(t.supported_versions) for t in problem.terminals}
        for tid in pk.members:
            testcase.assertIn(pk.version, sups[tid])
        k = pk.recipient_count
        testcase.assertEqual(k, len(pk.members))
        testcase.assertLessEqual(k, spec.max_slots)
        expected_raw = spec.header_len + spec.slot_cost * k
        testcase.assertEqual(pk.raw_length, expected_raw)
        expected_tier = spec.fitted_tier(k)
        testcase.assertIsNotNone(expected_tier)
        testcase.assertEqual(pk.wire_bytes, expected_tier)
        testcase.assertEqual(pk.tier, expected_tier)
        # 无冲突对
        pair_set = {tuple(sorted(p)) for p in problem.conflict_pairs}
        for i, a in enumerate(pk.members):
            for b in pk.members[i + 1 :]:
                testcase.assertNotIn(tuple(sorted((a, b))), pair_set)
    testcase.assertEqual(
        plan.total_bytes, sum(pk.wire_bytes for pk in plan.packets)
    )
    testcase.assertEqual(plan.packet_count, len(plan.packets))


class TestRandomOracleCrossValidation(unittest.TestCase):
    def test_200_deterministic_cases_match_brute_force(self):
        rng = random.Random(SEED)
        checked_feasible = 0
        checked_no_singleton = 0
        checked_limit = 0
        for case_index in range(N_CASES):
            ids, versions, supported, pairs, cap, mode, problem = make_case(rng)
            with self.subTest(case=case_index, ids=ids, cap=cap, mode=mode):
                result = solve(problem)
                oracle = brute_force_optimum(
                    ids, versions, supported, pairs, cap, mode
                )
                mp_full = min_packet_count(ids, versions, supported, pairs)
                block_cost = build_oracle_block_cost(
                    ids, versions, supported, pairs
                )
                singleton_dead = {
                    ids[p] for p in range(len(ids)) if block_cost[1 << p] >= 10**18
                }

                if mp_full is None:
                    # 存在单台不可收
                    checked_no_singleton += 1
                    self.assertFalse(result.ok)
                    self.assertEqual(result.diagnosis.code, "no_singleton")
                    self.assertEqual(
                        set(result.diagnosis.unreachable_terminals), singleton_dead
                    )
                    self.assertIsNone(oracle)
                    continue

                eff_cap = len(ids) if cap is None else min(cap, len(ids))
                if mp_full > eff_cap:
                    checked_limit += 1
                    self.assertIsNone(oracle)
                    self.assertFalse(result.ok, msg="库应判定上限内不可安排")
                    d = result.diagnosis
                    self.assertEqual(d.code, "packet_limit_exceeded")
                    self.assertEqual(d.minimum_packets, mp_full)
                    self.assertEqual(d.packet_limit, len(ids) if cap is None else cap)
                    # 诊断给出的最小不可安排组：用预言机成本表独立计算其最少包数
                    gpos = [ids.index(x) for x in d.obstruction_group]
                    gmask = sum(1 << p for p in gpos)

                    def mp_of(mask: int, memo: dict[int, int]) -> int:
                        if mask == 0:
                            return 0
                        if mask in memo:
                            return memo[mask]
                        anchor = mask & -mask
                        rest = mask ^ anchor
                        best = len(ids) + 1
                        sub = rest
                        while True:
                            block = sub | anchor
                            if block_cost[block] < 10**18:
                                best = min(best, 1 + mp_of(mask ^ block, memo))
                            if sub == 0:
                                break
                            sub = (sub - 1) & rest
                        memo[mask] = best
                        return best

                    group_mp = mp_of(gmask, {})
                    self.assertEqual(d.obstruction_required_packets, group_mp)
                    self.assertGreater(group_mp, eff_cap)
                    # 见证分组确实由诊断给出且覆盖该组
                    witnessed = sorted(
                        tid for part in d.witness_partition for tid in part
                    )
                    self.assertEqual(witnessed, sorted(d.obstruction_group))
                    continue

                # 可行：库的键必须与暴力最优键逐分量一致
                checked_feasible += 1
                self.assertIsNotNone(oracle)
                self.assertTrue(
                    result.ok,
                    msg=result.diagnosis.message if result.diagnosis else "",
                )
                plan = result.plan
                oracle_key, oracle_blocks = oracle
                self.assertEqual(plan.total_bytes, oracle_key[0])
                self.assertEqual(plan.packet_count, oracle_key[1])
                if mode == "assignment":
                    self.assertEqual(plan.canonical_assignment, oracle_key[2])
                else:
                    pos_of = {tid: i for i, tid in enumerate(ids)}
                    lib_blocks = tuple(
                        tuple(pos_of[tid] for tid in pk.members)
                        for pk in plan.packets
                    )
                    self.assertEqual(lib_blocks, oracle_blocks)
                assert_plan_meets_spec(self, problem, plan)

        # 确保随机批次确实覆盖了三类路径，避免“全是简单可行例”的假验证
        self.assertGreater(checked_feasible, 80)
        self.assertGreaterEqual(checked_no_singleton + checked_limit, 1)

    def test_n10_cases_match_brute_force(self):
        # n=10 时 Bell(10)=115975 个划分，暴力预言机仍可逐一枚举；
        # 用来验证 16 台规模以下的搜索键与重构在更大实例上仍与穷举一致。
        from broadcast_planner import TerminalSpec as _TS, VersionSpec as _VS

        rng = random.Random(424242)
        for case_index in range(5):
            n = 10
            ids = tuple(range(1, n + 1))
            vids = ["v1", "v2"]
            versions = {
                "v1": _VS(
                    "v1",
                    rng.choice([0, 8, 16]),
                    rng.choice([4, 10, 16]),
                    (32, 64, 128, 256, 512),
                    10,
                ),
                "v2": _VS(
                    "v2",
                    rng.choice([0, 24, 48]),
                    rng.choice([2, 8, 20]),
                    (64, 128, 256, 512),
                    10,
                ),
            }
            supported = [rng.sample(vids, rng.randint(1, 2)) for _ in range(n)]
            pairs = [
                (a, b)
                for j, a in enumerate(ids)
                for b in ids[j + 1 :]
                if rng.random() < 0.12
            ]
            cap = rng.choice([None, 2, 4, 6, 10])
            mode = rng.choice(["assignment", "blocks"])
            problem = BroadcastProblem(
                terminals=[_TS(t, s) for t, s in zip(ids, supported)],
                versions=versions,
                conflict_pairs=pairs,
                max_packets=cap,
                tie_break=mode,
            )
            with self.subTest(case=case_index, cap=cap, mode=mode):
                result = solve(problem)
                oracle = brute_force_optimum(
                    ids, versions, supported, pairs, cap, mode
                )
                if oracle is None:
                    self.assertFalse(result.ok)
                    self.assertIn(
                        result.diagnosis.code,
                        ("no_singleton", "packet_limit_exceeded"),
                    )
                else:
                    self.assertTrue(
                        result.ok,
                        msg=result.diagnosis.message if result.diagnosis else "",
                    )
                    key, blocks = oracle
                    plan = result.plan
                    self.assertEqual(
                        (plan.total_bytes, plan.packet_count), key[:2]
                    )
                    if mode == "assignment":
                        self.assertEqual(plan.canonical_assignment, key[2])
                    else:
                        pos_of = {tid: i for i, tid in enumerate(ids)}
                        lib_blocks = tuple(
                            tuple(pos_of[tid] for tid in pk.members)
                            for pk in plan.packets
                        )
                        self.assertEqual(lib_blocks, blocks)
                    assert_plan_meets_spec(self, problem, plan)


if __name__ == "__main__":
    unittest.main()
