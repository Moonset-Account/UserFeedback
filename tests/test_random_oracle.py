"""随机本地合成网络的交叉验证。

用一个**独立编写的阈值强制递归预言机**（基于“若所有流水位不低于 t，
则绑定约束处被迫取等”的刻画）与库的事件水填充实现逐流比对精确有理数
速率与水位；同时校验：

* 每条流满足 [min, max] 边界；
* 每条链路负载（独立重算）不超过容量，且与结果一致；
* 加权最大最小的瓶颈刻画：非上限流必存在一条饱和链路，且其水位等于
  该链路上所有流的最高水位；
* 有状态引擎多次随机更新容量后，与用当前定义全新求解完全一致。

随机种子固定，保证可复现。仅使用标准库。
"""

import os
import random
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wmmf import AllocationEngine, Flow, Link, compute_allocation  # noqa: E402


def gen_instance(rng):
    """生成一个小型随机网络：返回 (links, caps_dict, flows, specs)。"""
    n_links = rng.randint(2, 5)
    link_ids = [f"L{j}" for j in range(n_links)]
    caps = {lid: rng.randint(0, 14) for lid in link_ids}

    n_flows = rng.randint(1, 7)
    links = [Link(lid, caps[lid]) for lid in link_ids]
    flows = []
    specs = []
    weight_choices = [1, 1, 2, 3, Fraction(1, 2), Fraction(3, 2)]
    for i in range(n_flows):
        fid = f"f{i}"
        k = rng.randint(1, min(3, n_links))
        path = tuple(rng.sample(link_ids, k))
        weight = rng.choice(weight_choices)
        min_rate = rng.randint(0, 4)
        if rng.random() < 0.8:
            max_rate = min_rate + rng.randint(0, 8)
            max_spec = Fraction(max_rate)
        else:
            max_rate = None
            max_spec = None
        flows.append(
            Flow(
                fid, path, weight=weight,
                min_rate=min_rate, max_rate=max_rate,
            )
        )
        specs.append(
            {
                "id": fid,
                "path": path,
                "w": Fraction(weight),
                "m": Fraction(min_rate),
                "M": max_spec,
            }
        )
    return links, caps, flows, specs


def oracle(caps, specs):
    """独立的阈值强制递归实现，返回 ((rates, levels), min_loads)。

    不可行时第一个返回值为 None。
    """
    link_cap = {lid: Fraction(c) for lid, c in caps.items()}
    min_load = {lid: Fraction(0) for lid in link_cap}
    for s in specs:
        for lid in s["path"]:
            min_load[lid] += s["m"]
    if any(min_load[lid] > link_cap[lid] for lid in link_cap):
        return None, min_load

    base_residual = {
        lid: link_cap[lid] - min_load[lid] for lid in link_cap
    }
    by_id = {s["id"]: s for s in specs}
    fixed_surplus: dict[str, Fraction] = {}
    levels: dict[str, Fraction] = {}
    active = {s["id"] for s in specs}

    while active:
        residual = dict(base_residual)
        active_weight = {lid: Fraction(0) for lid in link_cap}
        for fid in active:
            for lid in by_id[fid]["path"]:
                active_weight[lid] += by_id[fid]["w"]
        for fid, x in fixed_surplus.items():
            for lid in by_id[fid]["path"]:
                residual[lid] -= x

        events = []
        for fid in active:
            s = by_id[fid]
            if s["M"] is not None:
                events.append(((s["M"] - s["m"]) / s["w"], "cap", fid))
        for lid in link_cap:
            if active_weight[lid] > 0:
                events.append(
                    (residual[lid] / active_weight[lid], "link", lid)
                )
        t = min(event[0] for event in events)

        freeze: set[str] = set()
        for level, kind, key in events:
            if level != t:
                continue
            if kind == "cap":
                freeze.add(key)
            else:
                for fid in active:
                    if key in by_id[fid]["path"]:
                        freeze.add(fid)
        assert freeze, "oracle: 每轮必须冻结至少一条流"

        for fid in freeze:
            s = by_id[fid]
            fixed_surplus[fid] = s["w"] * t
            levels[fid] = t
        active.difference_update(freeze)

    rates = {
        fid: by_id[fid]["m"] + fixed_surplus[fid] for fid in by_id
    }
    return (rates, levels), min_load


def assert_allocation_invariants(testcase, result, caps, specs):
    """对一个可行结果做独立的约束与 MMF 结构校验。"""
    testcase.assertTrue(result.feasible)
    rates = {fid: result.rate_of(fid) for fid in
             (s["id"] for s in specs)}
    levels = {fid: result.allocation_of(fid).water_level for fid in rates}
    by_id = {s["id"]: s for s in specs}

    # 1) 边界与精确类型
    for s in specs:
        fid = s["id"]
        alloc = result.allocation_of(fid)
        testcase.assertIsInstance(alloc.rate, Fraction)
        testcase.assertGreaterEqual(alloc.rate, s["m"])
        if s["M"] is not None:
            testcase.assertLessEqual(alloc.rate, s["M"])
            if alloc.at_cap:
                testcase.assertEqual(alloc.rate, s["M"])
        testcase.assertEqual(alloc.water_level, alloc.surplus / alloc.weight)

    # 2) 链路容量约束（独立重算负载）
    load = {lid: Fraction(0) for lid in caps}
    for s in specs:
        for lid in s["path"]:
            load[lid] += rates[s["id"]]
    for lid, cap in caps.items():
        testcase.assertLessEqual(
            load[lid], Fraction(cap),
            msg=f"链路 {lid} 过载: {load[lid]} > {cap}",
        )
        testcase.assertEqual(result.link_loads[lid], load[lid])
        testcase.assertEqual(
            result.residual_capacity[lid], Fraction(cap) - load[lid]
        )

    # 3) 加权最大最小的瓶颈刻画
    for s in specs:
        fid = s["id"]
        alloc = result.allocation_of(fid)
        if alloc.at_cap:
            continue  # 上限是硬约束，无需链路瓶颈
        found_bottleneck = False
        for lid in s["path"]:
            if load[lid] != Fraction(caps[lid]):
                continue  # 该链路未饱和
            max_level_on_link = max(
                levels[j]
                for j in levels
                if lid in by_id[j]["path"]
            )
            if levels[fid] == max_level_on_link:
                found_bottleneck = True
                break
        testcase.assertTrue(
            found_bottleneck,
            msg=(
                f"流 {fid} (λ={levels[fid]}) 既未触上限，"
                f"也没有饱和且同水位最高的瓶颈链路"
            ),
        )


class TestRandomizedOracleCrossCheck(unittest.TestCase):
    def test_60_seeds_match_independent_oracle(self):
        for seed in range(60):
            with self.subTest(seed=seed):
                rng = random.Random(20261204 + seed)
                links, caps, flows, specs = gen_instance(rng)
                result = compute_allocation(links, flows)
                oracle_result, min_load = oracle(caps, specs)

                overloaded = {
                    lid for lid, cap in caps.items()
                    if min_load[lid] > Fraction(cap)
                }
                if overloaded:
                    self.assertFalse(result.feasible)
                    self.assertEqual(
                        set(result.overloaded_links), overloaded
                    )
                    continue

                self.assertIsNotNone(oracle_result)
                rates, levels = oracle_result
                for s in specs:
                    fid = s["id"]
                    alloc = result.allocation_of(fid)
                    self.assertEqual(
                        alloc.rate, rates[fid],
                        msg=f"seed={seed} flow={fid} rate mismatch",
                    )
                    self.assertEqual(
                        alloc.water_level, levels[fid],
                        msg=f"seed={seed} flow={fid} level mismatch",
                    )
                assert_allocation_invariants(self, result, caps, specs)

    def test_random_capacity_updates_match_fresh_solve(self):
        for seed in range(25):
            with self.subTest(seed=seed):
                rng = random.Random(7700 + seed)
                links, caps, flows, specs = gen_instance(rng)
                engine = AllocationEngine(links, flows)
                engine.solve()

                current_caps = dict(caps)
                for step in range(6):
                    lid = rng.choice(list(current_caps))
                    new_cap = rng.randint(0, 16)
                    current_caps[lid] = new_cap
                    updated = engine.update_link_capacity(lid, new_cap)

                    fresh = compute_allocation(
                        list(engine.links.values()),
                        list(engine.flows.values()),
                    )
                    self.assertEqual(updated.feasible, fresh.feasible)
                    if updated.feasible:
                        self.assertEqual(
                            {fid: a.rate for fid, a in
                             updated.allocations.items()},
                            {fid: a.rate for fid, a in
                             fresh.allocations.items()},
                        )
                        self.assertEqual(
                            {fid: a.water_level for fid, a in
                             updated.allocations.items()},
                            {fid: a.water_level for fid, a in
                             fresh.allocations.items()},
                        )
                        assert_allocation_invariants(
                            self, updated, current_caps, specs
                        )
                    else:
                        # 不可行时，超额端口集合必须与独立最低保证汇总一致
                        min_load = {lid: Fraction(0) for lid in current_caps}
                        for s in specs:
                            for link_id in s["path"]:
                                min_load[link_id] += s["m"]
                        expected_over = {
                            link_id for link_id, cap in current_caps.items()
                            if min_load[link_id] > Fraction(cap)
                        }
                        self.assertEqual(
                            set(updated.overloaded_links), expected_over
                        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
