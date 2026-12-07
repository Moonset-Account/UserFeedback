"""最优性复核：用独立的“枚举全部盘内容子集 + 逐机器序列枚举”暴力预言机，
与 ``build_plan`` 的并集分支限界结果在大量固定种子随机小实例上对拍。

预言机与求解器共用同一个 ``simulate_machine``（空间/下载语义是题面口径），
但外层搜索是完全独立的实现路径：直接枚举每个层“盘上携带哪些版本”的
非空子集，再判断每台机器能否在该盘内容下找到可行序列。
"""

from __future__ import annotations

import itertools
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from packing_planner.solver import build_plan  # noqa: E402
from packing_planner.simulator import simulate_machine  # noqa: E402
from packing_planner.synthetic import (  # noqa: E402
    random_instance,
    scenario_demo,
    scenario_multi_variant_disk,
)


def machine_feasible_under_disk(machine, catalog, allowed_variants) -> bool:
    """在给定盘上可用版本集合（layer_id -> set[variant_id]）下，枚举机器序列。"""
    option_lists = [
        [v for v in catalog.variants(lid) if v.id in allowed_variants[lid]]
        for lid in machine.order
    ]
    if any(not lst for lst in option_lists):
        return False
    for combo in itertools.product(*option_lists):
        choices = {lid: v for lid, v in zip(machine.order, combo)}
        if simulate_machine(machine, catalog, choices).feasible:
            return True
    return False


def intrinsic_feasible_machine_ids(instance) -> set[str]:
    """即使目录中全部版本/字典都在盘上，机器是否存在可行序列。"""
    cat = instance.catalog
    full = {lid: {v.id for v in cat.variants(lid)} for lid in cat.layer_ids}
    return {
        m.id
        for m in instance.machines
        if machine_feasible_under_disk(m, cat, full)
    }


def brute_force_optimum_bytes(instance):
    """枚举所有盘内容（每层至少选一个版本子集），返回满足全部机器的最小盘字节。

    返回 None 表示不存在能让所有机器装完的盘内容。
    """
    cat = instance.catalog
    needed = instance.needed_layer_ids()
    subset_options = []
    for lid in needed:
        vs = cat.variants(lid)
        subs = []
        for r in range(1, len(vs) + 1):
            for combo in itertools.combinations(vs, r):
                subs.append(frozenset(v.id for v in combo))
        subset_options.append(subs)

    best = None
    for subsets in itertools.product(*subset_options):
        allowed = {lid: set(sub) for lid, sub in zip(needed, subsets)}
        total = 0
        dict_ids: set[str] = set()
        for lid, sub in zip(needed, subsets):
            for vid in sub:
                v = cat.get_variant(vid)
                total += v.stored
                if v.dictionary is not None:
                    dict_ids |= cat.dictionary_closure(v.dictionary)
        for did in dict_ids:
            total += cat.dictionary(did).size

        if all(
            machine_feasible_under_disk(m, cat, allowed) for m in instance.machines
        ):
            if best is None or total < best:
                best = total
    return best


class BruteForceCrossCheckTests(unittest.TestCase):
    def test_curated_scenarios_match_oracle(self) -> None:
        for inst in (scenario_multi_variant_disk(), scenario_demo()):
            result = build_plan(inst)
            oracle_best = brute_force_optimum_bytes(inst)
            intrinsic = intrinsic_feasible_machine_ids(inst)
            self.assertEqual(set(intrinsic), {m.id for m in inst.machines})
            self.assertTrue(result.ok)
            self.assertEqual(result.plan.total_bytes, oracle_best)

    def test_random_instances_seeded(self) -> None:
        checked_feasible = 0
        checked_infeasible = 0
        for seed in range(80):
            inst = random_instance(seed)
            result = build_plan(inst)
            intrinsic = intrinsic_feasible_machine_ids(inst)
            all_ids = {m.id for m in inst.machines}
            oracle_best = brute_force_optimum_bytes(inst)

            if len(intrinsic) == len(all_ids):
                # 所有机器本质可行 => 一定存在可行盘；求解器必须给出与暴力预言机
                # 完全相同的最小字节数。
                checked_feasible += 1
                self.assertTrue(
                    result.ok,
                    msg=f"seed={seed}: 所有机器本质可行但 solver ok=False: "
                    f"{result.infeasible_machine_ids}",
                )
                self.assertIsNotNone(oracle_best, msg=f"seed={seed}: oracle 未找到盘")
                self.assertEqual(
                    result.plan.total_bytes,
                    oracle_best,
                    msg=(
                        f"seed={seed}: solver={result.plan.total_bytes} "
                        f"oracle={oracle_best} "
                        f"machines={[(m.id, m.order, m.existing, m.temp_space, m.download_cap) for m in inst.machines]}"
                    ),
                )
                # 复核 solver 给出的每台机器账本确实可行，且其选用制品都在盘清单内。
                plan_keys = result.plan.artifact_keys
                for mid, rep in result.reports.items():
                    self.assertTrue(rep.feasible, msg=f"seed={seed} machine={mid}")
                    self.assertTrue(rep.option.support <= plan_keys)
            else:
                # 存在本质不可行机器：solver 报告的不可行集合必须与独立枚举一致。
                checked_infeasible += 1
                self.assertFalse(result.ok, msg=f"seed={seed}: 应报告不可行")
                self.assertEqual(
                    set(result.infeasible_machine_ids),
                    all_ids - intrinsic,
                    msg=f"seed={seed}: infeasible 集合不一致",
                )
                # 暴力枚举同样找不到满足全部机器的盘。
                self.assertIsNone(oracle_best)

        # 至少覆盖到两类情形，防止生成器总是只产生一种。
        self.assertGreater(checked_feasible, 0)
        self.assertGreater(checked_infeasible, 0, msg="随机种子未覆盖不可行情形")

    def test_specific_seed_artifacts_sanity(self) -> None:
        # 固定一个种子做结构健全性检查：结果账本步数与机器 order 等长。
        inst = random_instance(1234)
        result = build_plan(inst)
        for m in inst.machines:
            rep = result.report(m.id)
            if rep.result is not None:
                self.assertEqual(len(rep.result.steps), len(m.order))


if __name__ == "__main__":
    unittest.main(verbosity=2)
