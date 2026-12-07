"""求解器测试： curated 场景的精确最优解、不可行机器、序列化与渲染。"""

from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from packing_planner.report import plan_to_dict, render_plan  # noqa: E402
from packing_planner.solver import build_plan  # noqa: E402
from packing_planner.synthetic import (  # noqa: E402
    scenario_demo,
    scenario_infeasible_machines,
    scenario_multi_variant_disk,
)
from packing_planner.model import Instance, LayerCatalog, Machine, Variant, ORIGINAL  # noqa: E402


class MultiVariantDiskTests(unittest.TestCase):
    """手算的冲突场景：最优盘必须同时携带同层的原版与压缩版，恰为 340B。"""

    def setUp(self) -> None:
        self.result = build_plan(scenario_multi_variant_disk())

    def test_status_and_disk_bytes(self) -> None:
        self.assertTrue(self.result.ok)
        self.assertEqual(self.result.infeasible, ())
        self.assertIsNotNone(self.result.plan)
        self.assertEqual(self.result.plan.total_bytes, 340)
        keys = {f"{k[0]}:{k[1]}" for k in self.result.plan.artifact_keys}
        self.assertEqual(
            keys,
            {
                "V:L1-orig",
                "V:L1-dict",
                "V:L2-orig",
                "V:L2-dict",
                "D:D",
            },
        )
        # 每个层在盘上都有两个版本（两台机器各取所需）。
        self.assertEqual(
            {v.id for v in self.result.plan.variants_for_layer("L1")},
            {"L1-orig", "L1-dict"},
        )
        self.assertEqual(
            {v.id for v in self.result.plan.variants_for_layer("L2")},
            {"L2-orig", "L2-dict"},
        )
        self.assertEqual(self.result.plan.dictionary_ids, ("D",))

    def test_cap_machine_uses_both_dict_versions(self) -> None:
        rep = self.result.report("cap-machine")
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.option.variant_ids, ("L1-dict", "L2-dict"))
        res = rep.result
        # 下载 = 10+10+字典120 = 140 <= 150（边界内）。
        self.assertEqual(res.total_download, 140)
        self.assertLessEqual(res.total_download, 150)
        # 峰值 1130 / 2130；第 2 步为绑定步骤。
        self.assertEqual([s.peak for s in res.steps], [1130, 2130])
        self.assertEqual(res.max_peak, 2130)
        self.assertTrue(all(s.space_fits for s in res.steps))

    def test_space_machine_uses_both_originals_at_exact_boundary(self) -> None:
        rep = self.result.report("space-machine")
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.option.variant_ids, ("L1-orig", "L2-orig"))
        res = rep.result
        # 第 2 步峰值 = 已装输出 1000 + 输入 100 + 输出 1000 = 2100，恰等于容量。
        self.assertEqual(res.steps[1].peak, 2100)
        self.assertEqual(res.steps[1].capacity, 2100)
        self.assertTrue(res.steps[1].space_fits)
        # 下载 = 100+100 = 200，恰等于上限。
        self.assertEqual(res.total_download, 200)
        self.assertTrue(res.download_fits)

    def test_deterministic_repeated_solve(self) -> None:
        second = build_plan(scenario_multi_variant_disk())
        self.assertEqual(second.plan.total_bytes, self.result.plan.total_bytes)
        for mid in self.result.reports:
            self.assertEqual(
                self.result.report(mid).option.variant_ids,
                second.report(mid).option.variant_ids,
            )

    def test_json_serialization(self) -> None:
        data = plan_to_dict(self.result)
        self.assertEqual(data["status"], "optimal")
        self.assertEqual(data["disk"]["total_bytes"], 340)
        self.assertEqual(len(data["disk"]["variants"]), 4)
        self.assertEqual(data["disk"]["dictionaries"], [{"dict_id": "D", "size_bytes": 120}])
        # 必须能被标准 json 序列化（无 dataclass/元组泄漏）。
        text = json.dumps(data, ensure_ascii=False)
        self.assertIn("cap-machine", text)
        again = json.loads(text)
        self.assertEqual(again["machine_reports"]["space-machine"]["result"]["steps"][1]["peak_bytes"], 2100)


class InfeasibleMachinesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.result = build_plan(scenario_infeasible_machines())

    def test_reports_infeasible_machines_with_reasons(self) -> None:
        self.assertFalse(self.result.ok)
        self.assertEqual(
            set(self.result.infeasible_machine_ids),
            {"bad-space", "bad-baseline"},
        )
        reasons = {im.machine_id: im.reason for im in self.result.infeasible}
        self.assertEqual(reasons["bad-baseline"], "existing_over_capacity")
        self.assertEqual(reasons["bad-space"], "temp_space")
        messages = {im.machine_id: im.message for im in self.result.infeasible}
        self.assertIn("1500", messages["bad-baseline"])
        self.assertIn("2600", messages["bad-space"])

    def test_infeasible_machines_still_get_step_accounts(self) -> None:
        # bad-space 的最优（峰值最小）序列是 app-orig，账本停在违约步。
        rep_space = self.result.report("bad-space")
        self.assertFalse(rep_space.feasible)
        self.assertIsNotNone(rep_space.result)
        self.assertEqual(
            [s.variant_id for s in rep_space.result.steps], ["app-orig"]
        )
        self.assertEqual(rep_space.result.first_failure.code, "temp_space")
        self.assertEqual(rep_space.result.first_failure.peak, 2600)
        self.assertEqual(rep_space.result.first_failure.excess, 600)

        # bad-baseline 在第一步之前就违约，steps 为空但有结构化 failure。
        rep_base = self.result.report("bad-baseline")
        self.assertFalse(rep_base.feasible)
        self.assertEqual(rep_base.result.steps, ())
        self.assertEqual(rep_base.result.first_failure.code, "existing_over_capacity")

    def test_feasible_machine_still_gets_optimal_partial_disk(self) -> None:
        good = self.result.report("good")
        self.assertTrue(good.feasible)
        self.assertEqual(good.option.variant_ids, ("app-orig",))
        # 全局目标无法满足所有机器，但可行机器的最小盘仍被求出：app-orig=100B，
        # 不需要 500B 的 bigd 字典。
        self.assertIsNotNone(self.result.plan)
        self.assertEqual(self.result.plan.total_bytes, 100)
        self.assertEqual(
            [e.variant.id for e in self.result.plan.variant_entries], ["app-orig"]
        )
        self.assertEqual(self.result.plan.dictionary_ids, ())

    def test_json_marks_infeasible(self) -> None:
        data = plan_to_dict(self.result)
        self.assertEqual(data["status"], "infeasible")
        self.assertEqual(len(data["infeasible_machines"]), 2)
        self.assertIsNotNone(data["machine_reports"]["bad-space"]["result"])


class DemoScenarioTests(unittest.TestCase):
    def test_demo_shared_disk_is_optimal_and_feasible(self) -> None:
        result = build_plan(scenario_demo())
        self.assertTrue(result.ok)
        self.assertEqual(result.plan.total_bytes, 310)
        # 两台机器不同顺序，但选中的是同一组制品（共享盘收益）。
        self.assertEqual(
            result.report("edge-a").option.variant_ids,
            ("L1-dA", "L2-dB", "L3-dB"),
        )
        self.assertEqual(
            result.report("edge-b").option.variant_ids,
            ("L3-dB", "L2-dB", "L1-dA"),
        )
        for mid, rep in result.reports.items():
            self.assertTrue(rep.feasible, msg=f"{mid}: {rep.result.first_failure}")
            # 每台机器实际下载量都等于其支撑集成本 310。
            self.assertEqual(rep.result.total_download, 310)

    def test_render_contains_step_accounts(self) -> None:
        text = render_plan(build_plan(scenario_demo()))
        self.assertIn("离线安装盘装箱规划结果", text)
        self.assertIn("edge-a", text)
        self.assertIn("edge-b", text)
        self.assertIn("L2:L2-dB", text)
        self.assertIn("释放[DA,DB]", text)
        self.assertIn("盘上总字节 = 310 B", text)


class EmptyOrderMachineTests(unittest.TestCase):
    def test_empty_order_needs_empty_disk(self) -> None:
        cat = LayerCatalog(
            {"L": (Variant("L-o", "L", ORIGINAL, stored=10, output=100),)},
            {},
        )
        m = Machine(id="idle", order=(), temp_space=0, download_cap=0)
        inst = Instance(catalog=cat, machines=(m,), name="empty")
        result = build_plan(inst)
        self.assertTrue(result.ok)
        self.assertEqual(result.plan.total_bytes, 0)
        self.assertEqual(result.plan.variant_entries, ())
        rep = result.report("idle")
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.result.steps, ())
        self.assertEqual(rep.result.total_download, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
