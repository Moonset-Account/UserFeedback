"""测试五：端到端报告 —— 题面要求的全部输出项均齐备且自洽。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest

from capaudit import PendingKind, Reconciler

from fixtures import build_loaded_package


class EndToEndReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reconciler = Reconciler(build_loaded_package())

    def test_normal_audit_contains_all_required_sections(self) -> None:
        report = self.reconciler.audit("aa64", "normal")

        # 待核：未知父服务、未声明编号、父链环
        kinds = {item.kind for item in report.pending}
        self.assertIn(PendingKind.UNKNOWN_PARENT, kinds)
        self.assertIn(PendingKind.UNDECLARED_NUMBER, kinds)
        self.assertIn(PendingKind.PARENT_CYCLE, kinds)

        # 超额能力：每条都带继承/授权说明
        for finding in report.all_excess():
            self.assertTrue(finding.explanation)
            self.assertTrue(finding.inheritance_chain)
            self.assertTrue(finding.semantic)

        # 实际撤去的授权
        for removal in report.all_removals():
            self.assertTrue(removal.explanation)
            self.assertEqual(removal.service, "netd")
            self.assertEqual(removal.semantic, "net_raw")

    def test_excess_findings_match_effective_minus_minimum_per_service(self) -> None:
        report = self.reconciler.audit("aa64", "normal")
        for audit in report.services.values():
            expected = set(audit.effective) - set(audit.minimum_semantics)
            actual = {f.semantic for f in audit.excess}
            self.assertEqual(actual, expected, msg=f"服务 {audit.service} 超额集合不符")

    def test_every_effective_capability_has_origin_chain(self) -> None:
        report = self.reconciler.audit("aa64", "maint")
        for audit in report.services.values():
            for semantic, state in audit.effective.items():
                self.assertTrue(state.origins, msg=f"{audit.service}:{semantic} 无溯源")
                self.assertEqual(state.origins[-1].service, audit.service)

    def test_switch_report_sections(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")

        self.assertTrue(switch.stale_ancestor)
        self.assertTrue(switch.reconfirm)
        self.assertTrue(switch.pending)

        for finding in switch.stale_ancestor:
            self.assertTrue(finding.explanation)
            self.assertTrue(finding.inactive_chain)
            self.assertTrue(finding.origins)

        for finding in switch.reconfirm:
            self.assertTrue(finding.explanation)
            self.assertEqual(finding.granted_mode, "boot")
            self.assertIsNotNone(finding.number)

    def test_pending_covers_every_undeclared_reference_location(self) -> None:
        report = self.reconciler.audit("aa64", "normal")
        locations = {
            (item.service, item.where)
            for item in report.pending
            if item.kind is PendingKind.UNDECLARED_NUMBER
        }
        self.assertIn(("badsvc", "grants"), locations)
        self.assertIn(("badsvc", "mode_grants[normal]"), locations)
        self.assertIn(("badsvc", "clears"), locations)
        self.assertIn(("badsvc", "minimum"), locations)

    def test_full_package_semantics_never_compare_bare_numbers(self) -> None:
        # 整包视角：编号 12 在两架构含义不同，报告持续暴露该冲突
        for arch in ("aa64", "armv7"):
            report = self.reconciler.audit(arch, "normal")
            collision_numbers = [n for n, _ in report.number_collisions]
            self.assertIn(12, collision_numbers)

    def test_armv7_root_excess_and_minimum(self) -> None:
        report = self.reconciler.audit("armv7", "normal")
        root = report.services["root7"]
        # 最小能力 setuid（编号12）；另一个 setuid? 不——grants=(12,7)
        # 12->setuid 在最小内，7->setuid 同语义也在最小集合内，因此无超额
        self.assertEqual(root.minimum_semantics, frozenset({"setuid"}))
        self.assertEqual(set(root.effective), {"setuid"})
        self.assertEqual(root.excess, ())


if __name__ == "__main__":
    unittest.main()
