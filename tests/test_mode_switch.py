"""测试三：运行模式条件授权与模式切换（旧祖先进程、重新确认）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest

from capaudit import GrantKind, Reconciler

from fixtures import build_package


class ModeSwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reconciler = Reconciler(build_package())

    # ---- 模式条件授权只在对应模式生效 --------------------------------
    def test_mode_grant_only_effective_in_granted_mode(self) -> None:
        normal = self.reconciler.audit("aa64", "normal")
        maint = self.reconciler.audit("aa64", "maint")

        self.assertNotIn("dac_override", normal.services["netd"].effective)
        state = maint.services["netd"].effective["dac_override"]
        self.assertIs(state.origins[0].kind, GrantKind.MODE_CONDITIONAL)
        self.assertEqual(state.origins[0].mode, "maint")

    def test_mode_grant_is_excess_when_not_in_minimum(self) -> None:
        maint = self.reconciler.audit("aa64", "maint")
        netd = maint.services["netd"]
        excess_semantics = {f.semantic for f in netd.excess}
        self.assertIn("dac_override", excess_semantics)
        finding = next(f for f in netd.excess if f.semantic == "dac_override")
        self.assertIn("maint", finding.explanation)

    def test_boot_mode_grant_appears_only_in_boot(self) -> None:
        boot = self.reconciler.audit("aa64", "boot")
        normal = self.reconciler.audit("aa64", "normal")
        self.assertIn("audit_write", boot.services["initd"].effective)
        self.assertNotIn("audit_write", normal.services["initd"].effective)

    # ---- boot -> normal 切换 -----------------------------------------
    def test_switch_boot_to_normal_finds_stale_ancestor(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")

        # collector 全模式运行，但父 bootonly 仅 boot 模式运行
        stale = {
            (f.service, f.semantic): f for f in switch.stale_ancestor
        }
        self.assertIn(("collector", "net_raw"), stale)
        self.assertIn(("collector", "audit_write"), stale)
        finding = stale[("collector", "net_raw")]
        self.assertEqual(finding.nearest_stale_ancestor, "bootonly")
        self.assertEqual(finding.inactive_chain, ("bootonly", "collector"))
        self.assertIn("bootonly", finding.explanation)

    def test_switch_boot_to_normal_finds_reconfirm(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")

        reconfirm_keys = {(f.service, f.semantic) for f in switch.reconfirm}
        # boot 模式条件授权 audit_write 沿继承链到达这些服务
        self.assertIn(("initd", "audit_write"), reconfirm_keys)
        self.assertIn(("logd", "audit_write"), reconfirm_keys)
        self.assertIn(("collector", "audit_write"), reconfirm_keys)

        initd_finding = next(
            f for f in switch.reconfirm if f.service == "initd"
        )
        self.assertEqual(initd_finding.grant_service, "initd")
        self.assertEqual(initd_finding.granted_mode, "boot")
        self.assertEqual(initd_finding.number, 20)
        self.assertIn("重新确认", initd_finding.explanation)

    def test_stale_and_reconfirm_can_overlap(self) -> None:
        # collector 的 audit_write 同时命中旧祖先依赖与重新确认
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")
        stale_keys = {(f.service, f.semantic) for f in switch.stale_ancestor}
        reconfirm_keys = {(f.service, f.semantic) for f in switch.reconfirm}
        self.assertIn(("collector", "audit_write"), stale_keys)
        self.assertIn(("collector", "audit_write"), reconfirm_keys)

    def test_inactive_service_in_new_mode_produces_no_findings(self) -> None:
        # bootonly 在 normal 下不运行，自身不产生运行期依赖发现
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")
        self.assertNotIn(
            "bootonly", {f.service for f in switch.stale_ancestor}
        )
        self.assertNotIn(
            "bootonly", {f.service for f in switch.reconfirm}
        )

    def test_capability_revoked_by_switch_is_absent_from_new_audit(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")
        self.assertIn(
            "audit_write", switch.old_audit.services["initd"].effective
        )
        self.assertNotIn(
            "audit_write", switch.new_audit.services["initd"].effective
        )

    # ---- normal -> maint 切换 ----------------------------------------
    def test_switch_normal_to_maint(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "normal", "maint")
        # bootonly 在两个模式下都不运行，collector 的继承依赖在两个模式下同样失效，
        # 切换不改变失效事实：stale 依据旧模式有效状态判定，boot 授权从未生效，
        # 因此 normal->maint 不应出现 audit_write 的重新确认项
        reconfirm_semantics = {f.semantic for f in switch.reconfirm}
        self.assertNotIn("audit_write", reconfirm_semantics)

        # maint 的条件授权 dac_override 在新模式审计中生效
        self.assertIn(
            "dac_override", switch.new_audit.services["netd"].effective
        )
        self.assertNotIn(
            "dac_override", switch.old_audit.services["netd"].effective
        )

    def test_switch_report_carries_both_audits_and_mode_names(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")
        self.assertEqual(switch.old_mode, "boot")
        self.assertEqual(switch.new_mode, "normal")
        self.assertEqual(switch.architecture, "aa64")
        self.assertEqual(switch.old_audit.mode, "boot")
        self.assertEqual(switch.new_audit.mode, "normal")

    def test_switch_merges_pending_from_both_audits(self) -> None:
        switch = self.reconciler.switch_mode("aa64", "boot", "normal")
        # 待核条目与单次审计一致（同一架构的静态问题不重复计）
        self.assertEqual(len(switch.pending), len(switch.new_audit.pending))


if __name__ == "__main__":
    unittest.main()
