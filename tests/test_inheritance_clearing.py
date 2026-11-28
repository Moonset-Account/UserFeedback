"""测试二：继承链、清除规则、超额能力溯源与实际撤去的授权。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest

from capaudit import GrantKind, PendingKind, Reconciler

from fixtures import build_package


class InheritanceAndClearingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.report = Reconciler(build_package()).audit("aa64", "normal")
        self.services = self.report.services

    # ---- 有效能力与继承路径 ------------------------------------------
    def test_root_direct_grant_effective(self) -> None:
        initd = self.services["initd"]
        state = initd.effective["net_raw"]
        self.assertEqual(len(state.origins), 1)
        self.assertIs(state.origins[0].kind, GrantKind.DIRECT)
        self.assertEqual(state.origins[0].service, "initd")

    def test_child_inherits_parent_capability_with_chain(self) -> None:
        logd = self.services["logd"]
        state = logd.effective["net_raw"]
        kinds = [o.kind for o in state.origins]
        services = [o.service for o in state.origins]
        self.assertEqual(kinds, [GrantKind.DIRECT, GrantKind.INHERITED])
        self.assertEqual(services, ["initd", "logd"])

    def test_deep_inheritance_chain(self) -> None:
        # netd 经 logd 继承 initd 的能力（net_raw 被自身清除，sys_time 仍在）
        netd = self.services["netd"]
        state = netd.effective["sys_time"]
        services = [o.service for o in state.origins]
        self.assertEqual(services, ["logd", "netd"])
        self.assertIs(state.origins[0].kind, GrantKind.DIRECT)
        self.assertIs(state.origins[1].kind, GrantKind.INHERITED)

    # ---- 清除与实际撤去 ----------------------------------------------
    def test_clear_removes_inherited_capability(self) -> None:
        netd = self.services["netd"]
        self.assertNotIn("net_raw", netd.effective)
        self.assertEqual(len(netd.removals), 1)
        removal = netd.removals[0]
        self.assertEqual(removal.semantic, "net_raw")
        self.assertEqual(removal.number, 12)
        self.assertEqual(removal.cleared_from, "initd")
        self.assertIn("initd", removal.explanation)
        self.assertIn("net_raw", removal.explanation)

    def test_clear_of_not_held_capability_is_noop(self) -> None:
        clearer = self.services["clearer"]
        self.assertEqual(clearer.removals, ())
        # 未持有的 sys_time 本就不在有效集合
        self.assertNotIn("sys_time", clearer.effective)
        # 从 initd 继承的 net_raw 不受影响
        self.assertIn("net_raw", clearer.effective)

    def test_all_removals_collected_at_report_level(self) -> None:
        removals = self.report.all_removals()
        self.assertEqual(len(removals), 1)
        self.assertEqual(removals[0].service, "netd")

    # ---- 超额能力及继承说明 ------------------------------------------
    def test_excess_capability_reports_inheritance_explanation(self) -> None:
        # logd 最小能力含 sys_time 与 net_raw；setuid 等不在内
        # logd 有效集合：net_raw(继承)、sys_time(直接) -> 无超额
        self.assertEqual(self.services["logd"].excess, ())

    def test_excess_on_root_direct_grant(self) -> None:
        # initd 最小能力只有 net_raw；无其他有效能力（normal 下无模式授权）
        self.assertEqual(self.services["initd"].excess, ())

    def test_excess_on_inheriting_service(self) -> None:
        # netd 有效：sys_time（最小内）；net_raw 已清除；maint 授权不生效
        # 无超额
        self.assertEqual(self.services["netd"].excess, ())

    def test_regranted_capability_resets_origin_chain(self) -> None:
        regranted = self.services["regranted"]
        state = regranted.effective["sys_time"]
        # 直接授权在本服务重置溯源链，不再追溯 logd
        self.assertEqual(len(state.origins), 1)
        self.assertIs(state.origins[0].kind, GrantKind.DIRECT)
        self.assertEqual(state.origins[0].service, "regranted")
        self.assertEqual(state.origins[0].number, 3)

    def test_excess_finding_for_direct_grant_beyond_minimum(self) -> None:
        # agent 最小能力为空，直接授权 setuid -> 超额
        agent = self.services["agent"]
        self.assertEqual(len(agent.excess), 1)
        finding = agent.excess[0]
        self.assertEqual(finding.semantic, "setuid")
        self.assertEqual(finding.number, 7)
        self.assertIn("直接声明授权", finding.explanation)

    def test_excess_finding_for_inherited_capability(self) -> None:
        # clearer 最小能力为空但继承了 net_raw -> 超额且带完整继承路径
        clearer = self.services["clearer"]
        finding = next(f for f in clearer.excess if f.semantic == "net_raw")
        self.assertEqual(
            [o.service for o in finding.inheritance_chain], ["initd", "clearer"]
        )
        self.assertIn("initd -> clearer", finding.explanation)

    # ---- 待核：未声明编号与未知父服务、父链环 --------------------------
    def test_undeclared_numbers_are_pending(self) -> None:
        pending_numbers = {
            item.number
            for item in self.report.pending
            if item.kind is PendingKind.UNDECLARED_NUMBER
        }
        self.assertEqual(pending_numbers, {99, 66, 88, 77})

    def test_undeclared_number_excluded_from_effective(self) -> None:
        badsvc = self.services["badsvc"]
        # 本地未声明的授权（99）与模式授权（66）均不进入有效集合
        self.assertNotIn("dac_override", badsvc.effective)  # 99 本应映射到的语义
        # 但从父服务合法继承的能力不受影响
        self.assertIn("net_raw", badsvc.effective)
        self.assertEqual(badsvc.minimum_semantics, frozenset())  # 77 未声明
        # 非法 clear（88）不产生撤去记录；合法继承来的 net_raw 仍保留
        self.assertEqual(badsvc.removals, ())
        # 合法继承能力超出空的最小能力表，仍按超额报告
        self.assertEqual(
            {f.semantic for f in badsvc.excess}, {"net_raw"}
        )

    def test_unknown_parent_is_pending_but_service_still_audited(self) -> None:
        parents = [
            item
            for item in self.report.pending
            if item.kind is PendingKind.UNKNOWN_PARENT
        ]
        self.assertEqual(len(parents), 1)
        self.assertEqual(parents[0].service, "agent")
        # 父缺失按根服务处理，直接授权仍然有效
        self.assertIn("setuid", self.services["agent"].effective)

    def test_parent_cycle_is_pending_and_members_skipped(self) -> None:
        cycles = [
            item
            for item in self.report.pending
            if item.kind is PendingKind.PARENT_CYCLE
        ]
        self.assertEqual(len(cycles), 1)
        self.assertNotIn("cyc_a", self.services)
        self.assertNotIn("cyc_b", self.services)

    def test_pending_items_deduplicated(self) -> None:
        keys = [
            (i.kind, i.detail, i.service, i.number, i.where)
            for i in self.report.pending
        ]
        self.assertEqual(len(keys), len(set(keys)))


if __name__ == "__main__":
    unittest.main()
