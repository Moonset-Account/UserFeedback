"""验收引擎测试：可见/高密级范围、安全模式继承限制与 R1-R8 规则修订项。"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from handover_acceptance.acceptance import (
    RULE_GATING_FAILED,
    RULE_HOT_UNPLUG_GATING,
    RULE_MISSING_SWITCH_RULE,
    RULE_PAGE_NOT_APPROVED,
    RULE_RESET_DEFAULT_MISMATCH,
    RULE_RESET_DECLARED_NOT_USED,
    RULE_ROLE_DENIED,
    RULE_UNSAFE_INHERITANCE,
    RULE_UNUSED_ROLE_CLAIM,
    SEVERITY_ERROR,
    evaluate,
    evaluate_file,
)
from handover_acceptance.model import State
from handover_acceptance.ranges import ranges_equal

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "examples"
    / "synthetic_state.json"
)


def load_fixture() -> dict:
    with open(FIXTURE, "r", encoding="utf-8") as handle:
        return json.load(handle)


def find_process(report: dict, process_id: str) -> dict:
    for process in report["processes"]:
        if process["process_id"] == process_id:
            return process
    raise AssertionError(f"报告中缺少流程 {process_id}")


def rules_of(process_report: dict) -> set[str]:
    return {finding["rule"] for finding in process_report["findings"]}


def visible_map(process_report: dict) -> dict[str, list]:
    return {
        item["page_id"]: item["ranges"]
        for item in process_report["visible_ranges"]
    }


def high_map(process_report: dict) -> dict[str, dict]:
    return {
        item["page_id"]: {
            "ranges": item["ranges"],
            "exposure_detail": item["exposure_detail"],
        }
        for item in process_report["high_classification_ranges"]
    }


class FixtureEndToEndTest(unittest.TestCase):
    """对 examples/synthetic_state.json 的端到端验收。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.report = evaluate_file(FIXTURE)
        cls.data = load_fixture()

    def test_report_is_json_serializable(self) -> None:
        # 完整报告必须可 JSON 序列化（交付物形式）
        encoded = json.dumps(self.report, ensure_ascii=False)
        self.assertEqual(json.loads(encoded), self.report)

    def test_summary_counts(self) -> None:
        summary = self.report["summary"]
        self.assertEqual(summary["processes"], 2)
        self.assertEqual(
            summary["findings_error"] + summary["findings_warning"],
            summary["findings_total"],
        )

    def test_clean_process_has_no_findings(self) -> None:
        process = find_process(self.report, "proc-factory-calibration")
        self.assertEqual(process["findings"], [])
        self.assertEqual(
            process["reachable_modes"],
            ["safe", "maintenance", "normal"],
        )
        self.assertEqual(
            process["transitions"],
            [
                {"event": "enter_maintenance", "to_mode": "maintenance"},
                {"event": "hard_reset", "to_mode": "normal"},
                {"event": "enter_maintenance", "to_mode": "maintenance"},
            ],
        )

    def test_clean_process_visible_public_ranges(self) -> None:
        process = find_process(self.report, "proc-factory-calibration")
        visible = visible_map(process)
        # 公开字段 = 整页减去内部字段
        self.assertTrue(
            ranges_equal(visible["power"], [[1, 5], [8, 10], [12, 13]])
        )
        self.assertTrue(ranges_equal(visible["thermal"], [[1, 7]]))
        self.assertTrue(
            ranges_equal(visible["calibration"], [[1, 4], [7, 11]])
        )
        # factory 未批准且未触达，不得出现在可见范围
        self.assertNotIn("factory", visible)

    def test_clean_process_high_ranges_full_exposure(self) -> None:
        process = find_process(self.report, "proc-factory-calibration")
        high = high_map(process)
        self.assertTrue(
            ranges_equal(high["power"]["ranges"], [[5, 8], [10, 12]])
        )
        self.assertEqual(high["power"]["exposure_detail"], "full")
        self.assertTrue(ranges_equal(high["thermal"]["ranges"], [[7, 9]]))
        self.assertTrue(
            ranges_equal(high["calibration"]["ranges"], [[4, 7]])
        )
        # 全部高密级页面均曾以 full 详细度触达，维修图像必须精度降低
        self.assertTrue(
            all(item["exposure_detail"] == "full" for item in high.values())
        )

    def test_repair_process_finding_rules(self) -> None:
        process = find_process(self.report, "proc-ext-repair")
        self.assertEqual(
            rules_of(process),
            {
                RULE_UNSAFE_INHERITANCE,
                RULE_PAGE_NOT_APPROVED,
                RULE_GATING_FAILED,
                RULE_HOT_UNPLUG_GATING,
            },
        )

    def test_repair_process_r1_explicit_full_inheritance(self) -> None:
        process = find_process(self.report, "proc-ext-repair")
        r1 = [
            f
            for f in process["findings"]
            if f["rule"] == RULE_UNSAFE_INHERITANCE
        ]
        # unsafe_safe 显式 inherit_detail=full，继承 normal 的三个 full 授权
        self.assertEqual(len(r1), 3)
        self.assertTrue(
            all(f["severity"] == SEVERITY_ERROR for f in r1)
        )
        self.assertEqual(
            {f["ref"]["safe_mode"] for f in r1}, {"unsafe_safe"}
        )
        self.assertEqual(
            sorted(f["ref"]["page_id"] for f in r1),
            ["calibration", "power", "thermal"],
        )

    def test_repair_process_r2_unapproved_page(self) -> None:
        process = find_process(self.report, "proc-ext-repair")
        r2 = [
            f
            for f in process["findings"]
            if f["rule"] == RULE_PAGE_NOT_APPROVED
        ]
        self.assertEqual(len(r2), 1)
        self.assertEqual(r2[0]["ref"]["page_id"], "factory")
        # factory 未在 approved_pages 中，不能进入可见范围
        self.assertNotIn("factory", visible_map(process))

    def test_repair_process_r3_gating_after_hot_unplug(self) -> None:
        process = find_process(self.report, "proc-ext-repair")
        r3 = [
            f
            for f in process["findings"]
            if f["rule"] == RULE_GATING_FAILED
        ]
        # dock 在第一次非重置切换后被热拔，此后三个快照均门控失败
        self.assertGreaterEqual(len(r3), 1)
        self.assertTrue(
            all(f["ref"]["accessory_id"] == "dock" for f in r3)
        )

    def test_repair_process_r5_warning_and_calibration_visibility(self) -> None:
        process = find_process(self.report, "proc-ext-repair")
        r5 = [
            f
            for f in process["findings"]
            if f["rule"] == RULE_HOT_UNPLUG_GATING
        ]
        self.assertEqual(len(r5), 1)
        # 热拔前 maintenance 快照曾成功观察 calibration，故公开字段仍可见
        visible = visible_map(process)
        self.assertIn("calibration", visible)
        # 高密级范围只反映公开触达（从未在配件缺失下泄露内部详细度）
        high = high_map(process)
        self.assertEqual(high["calibration"]["exposure_detail"], "public")

    def test_repair_process_power_thermal_full_exposure_kept(self) -> None:
        process = find_process(self.report, "proc-ext-repair")
        high = high_map(process)
        self.assertEqual(high["power"]["exposure_detail"], "full")
        self.assertEqual(high["thermal"]["exposure_detail"], "full")

    def test_global_unused_role_claim(self) -> None:
        global_rules = {f["rule"] for f in self.report["global_findings"]}
        self.assertIn(RULE_UNUSED_ROLE_CLAIM, global_rules)
        orphan = next(
            f
            for f in self.report["global_findings"]
            if f["rule"] == RULE_UNUSED_ROLE_CLAIM
        )
        self.assertEqual(orphan["ref"]["role_claim"], "claim-orphan")


class SafeModeInheritanceTest(unittest.TestCase):
    """安全模式继承语义：公开可继承、内部详细度不可继承。"""

    def setUp(self) -> None:
        self.data = load_fixture()

    def _single_process_report(self, data: dict, process_id: str = "p") -> dict:
        report = evaluate(data)
        return find_process(report, process_id)

    def test_safe_mode_silently_downgrades_full_without_r1(self) -> None:
        # safe（inherit_detail=public）继承 normal 的 full 授权：
        # 正确防御行为，降级为公开且不产生 R1
        data = copy.deepcopy(self.data)
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-ext-maintainer",
                "entry_mode": "safe",
                "reset_event": "soft_reset",
                "hot_unplug": None,
                "events": [],
                "approved_pages": ["power", "thermal", "calibration"],
            }
        ]
        process = self._single_process_report(data)
        self.assertNotIn(
            RULE_UNSAFE_INHERITANCE, rules_of(process)
        )
        high = high_map(process)
        # 安全模式只能拿到公开字段，内部范围仅以 public 级别登记
        for item in high.values():
            self.assertEqual(item["exposure_detail"], "public")

    def test_safe_mode_own_full_grant_is_r1(self) -> None:
        data = copy.deepcopy(self.data)
        data["modes"] = [
            {
                "mode_id": "safe",
                "safe": True,
                "inherits": [],
                "inherit_detail": "public",
                "page_grants": [
                    {"page_id": "power", "detail": "full"}
                ],
            }
        ]
        data["boot_defaults"] = {
            "soft_reset": "safe",
            "hard_reset": "safe",
        }
        data["switch_rules"] = [
            {
                "from_mode": "safe",
                "event": "soft_reset",
                "to_mode": "safe",
                "roles": None,
            }
        ]
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-ext-maintainer",
                "entry_mode": "safe",
                "reset_event": "soft_reset",
                "hot_unplug": None,
                "events": [],
                "approved_pages": ["power"],
            }
        ]
        process = self._single_process_report(data)
        r1 = [
            f
            for f in process["findings"]
            if f["rule"] == RULE_UNSAFE_INHERITANCE
        ]
        self.assertEqual(len(r1), 1)
        self.assertEqual(r1[0]["ref"]["page_id"], "power")
        # 降级后高密级仅为 public 级别
        self.assertEqual(
            high_map(process)["power"]["exposure_detail"], "public"
        )

    def test_own_grant_overrides_inherited(self) -> None:
        data = copy.deepcopy(self.data)
        # maintenance 自身对 calibration 的 full 授权应覆盖继承链
        state = State.build(data)
        maintenance = state.modes["maintenance"]
        grant = maintenance.grant_for("calibration")
        self.assertIsNotNone(grant)
        self.assertEqual(grant.detail, "full")


class SwitchAndResetTest(unittest.TestCase):
    """模式切换表、角色门、软/硬重置默认值与热拔交错。"""

    def setUp(self) -> None:
        self.data = load_fixture()

    def test_role_denied_blocks_transition(self) -> None:
        data = copy.deepcopy(self.data)
        # 外部维修人员尝试进入仅 factory-engineer 可用的 enter_factory
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-ext-maintainer",
                "entry_mode": "safe",
                "reset_event": "soft_reset",
                "hot_unplug": None,
                "events": ["enter_factory"],
                "approved_pages": ["power"],
            }
        ]
        process = find_process(evaluate(data), "p")
        self.assertIn(RULE_ROLE_DENIED, rules_of(process))
        # 被拒绝后模式保持 safe
        self.assertEqual(process["reachable_modes"], ["safe"])
        self.assertEqual(
            process["transitions"],
            [{"event": "enter_factory", "to_mode": "safe"}],
        )

    def test_missing_switch_rule_blocks_transition(self) -> None:
        data = copy.deepcopy(self.data)
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-ext-maintainer",
                "entry_mode": "safe",
                "reset_event": "soft_reset",
                "hot_unplug": None,
                "events": ["enter_normal"],
                "approved_pages": ["power"],
            }
        ]
        process = find_process(evaluate(data), "p")
        self.assertIn(RULE_MISSING_SWITCH_RULE, rules_of(process))
        self.assertEqual(process["reachable_modes"], ["safe"])

    def test_soft_and_hard_reset_restore_different_defaults(self) -> None:
        data = copy.deepcopy(self.data)
        self.assertEqual(
            data["boot_defaults"]["soft_reset"], "safe"
        )
        self.assertEqual(
            data["boot_defaults"]["hard_reset"], "normal"
        )
        # 同一入口分别走软重置/硬重置，落点模式不同
        def run(event: str) -> str:
            local = copy.deepcopy(data)
            local["approved_processes"] = [
                {
                    "process_id": "p",
                    "role_claim": "claim-factory-engineer",
                    "entry_mode": "maintenance",
                    "reset_event": event,
                    "hot_unplug": None,
                    "events": [event],
                    "approved_pages": ["power", "thermal", "calibration"],
                }
            ]
            report = find_process(evaluate(local), "p")
            return report["transitions"][0]["to_mode"]

        self.assertEqual(run("soft_reset"), "safe")
        self.assertEqual(run("hard_reset"), "normal")

    def test_reset_default_mismatch_with_switch_table(self) -> None:
        data = copy.deepcopy(self.data)
        # 把 maintenance 的软重置切换表目标改为 normal，与启动默认 safe 冲突
        for rule in data["switch_rules"]:
            if (
                rule["from_mode"] == "maintenance"
                and rule["event"] == "soft_reset"
            ):
                rule["to_mode"] = "normal"
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-factory-engineer",
                "entry_mode": "maintenance",
                "reset_event": "soft_reset",
                "hot_unplug": None,
                "events": ["soft_reset"],
                "approved_pages": ["power", "thermal", "calibration"],
            }
        ]
        process = find_process(evaluate(data), "p")
        self.assertIn(RULE_RESET_DEFAULT_MISMATCH, rules_of(process))
        # 实际落点仍以启动默认值为准
        self.assertEqual(
            process["transitions"][0]["to_mode"], "safe"
        )

    def test_hot_unplug_on_non_reset_event(self) -> None:
        data = copy.deepcopy(self.data)
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-factory-engineer",
                "entry_mode": "safe",
                "reset_event": "hard_reset",
                "hot_unplug": "dock",
                "events": ["enter_maintenance", "hard_reset"],
                "approved_pages": ["power", "thermal", "calibration"],
            }
        ]
        process = find_process(evaluate(data), "p")
        # 非重置切换也会执行热拔，随后 calibration 门控失败
        self.assertIn(RULE_GATING_FAILED, rules_of(process))
        # 硬重置不会恢复配件挂载
        gating = [
            f
            for f in process["findings"]
            if f["rule"] == RULE_GATING_FAILED
        ]
        self.assertTrue(
            all(f["ref"]["page_id"] == "calibration" for f in gating)
        )


    def test_declared_reset_event_not_used(self) -> None:
        data = copy.deepcopy(self.data)
        data["approved_processes"] = [
            {
                "process_id": "p",
                "role_claim": "claim-ext-maintainer",
                "entry_mode": "safe",
                "reset_event": "hard_reset",
                "hot_unplug": None,
                "events": ["enter_maintenance"],
                "approved_pages": ["power"],
            }
        ]
        process = find_process(evaluate(data), "p")
        self.assertIn(RULE_RESET_DECLARED_NOT_USED, rules_of(process))
        r9 = next(
            f
            for f in process["findings"]
            if f["rule"] == RULE_RESET_DECLARED_NOT_USED
        )
        self.assertEqual(r9["severity"], "warning")
        self.assertEqual(r9["ref"]["reset_event"], "hard_reset")


class BoundaryTest(unittest.TestCase):
    """边界：无内部字段、全内部字段、无授权页面（default-deny）。"""

    def _base(self) -> dict:
        return {
            "schema_version": 1,
            "device_id": "dev-boundary",
            "pages": [
                # 无内部字段
                {"page_id": "open", "total_fields": 3, "internal_ranges": []},
                # 全内部字段
                {"page_id": "sealed", "total_fields": 2, "internal_ranges": [[1, 3]]},
                # 无任何模式授权的页面
                {"page_id": "orphan", "total_fields": 2, "internal_ranges": [[2, 3]]},
            ],
            "modes": [
                {
                    "mode_id": "normal",
                    "safe": False,
                    "inherits": [],
                    "inherit_detail": "public",
                    "page_grants": [
                        {"page_id": "open", "detail": "full"},
                        {"page_id": "sealed", "detail": "full"},
                    ],
                }
            ],
            "boot_defaults": {
                "soft_reset": "normal",
                "hard_reset": "normal",
            },
            "accessories": [],
            "role_claims": [{"claim_id": "c1", "roles": ["r1"]}],
            "switch_rules": [
                {
                    "from_mode": "normal",
                    "event": "soft_reset",
                    "to_mode": "normal",
                    "roles": None,
                }
            ],
            "approved_processes": [
                {
                    "process_id": "p",
                    "role_claim": "c1",
                    "entry_mode": "normal",
                    "reset_event": "soft_reset",
                    "hot_unplug": None,
                    "events": ["soft_reset"],
                    "approved_pages": ["open", "sealed", "orphan"],
                }
            ],
        }

    def test_boundary_visibility_and_high_ranges(self) -> None:
        report = evaluate(self._base())
        process = find_process(report, "p")
        visible = visible_map(process)
        high = high_map(process)

        # 无内部字段：整页可见，且不进入高密级清单
        self.assertTrue(ranges_equal(visible["open"], [[1, 4]]))
        self.assertNotIn("open", high)

        # 全内部字段：无公开字段可见；高密级覆盖整页
        self.assertNotIn("sealed", visible)
        self.assertTrue(ranges_equal(high["sealed"]["ranges"], [[1, 3]]))
        self.assertEqual(high["sealed"]["exposure_detail"], "full")

        # 无授权页面：default-deny，既不可见也不产生高密级条目
        self.assertNotIn("orphan", visible)
        self.assertNotIn("orphan", high)
        # 无授权不产生越权 finding（页面根本未触达）；
        # 该流程正确使用了声明的软重置事件，因此没有任何 finding
        self.assertEqual(process["findings"], [])

    def test_empty_events_only_entry_snapshot(self) -> None:
        data = self._base()
        data["approved_processes"][0]["events"] = []
        report = evaluate(data)
        process = find_process(report, "p")
        self.assertEqual(process["transitions"], [])
        self.assertEqual(process["reachable_modes"], ["normal"])
        self.assertIn(RULE_RESET_DECLARED_NOT_USED, rules_of(process))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
