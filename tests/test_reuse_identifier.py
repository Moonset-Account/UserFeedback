"""题面明确要求的复核：两个容器复用同一资源标识 ``logo`` 却拥有不同密级。

直接复用 ``examples/reuse_identifier_check.py`` 中的合成场景构造器，
保证测试与交付的示例脚本针对同一份数据。
"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))

import reuse_identifier_check as demo  # noqa: E402

from dlpdecision import Classification, solve  # noqa: E402
from dlpdecision.report import result_to_json, render_text  # noqa: E402


class ReuseIdentifierScopingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.request = demo.build_request()
        cls.result = solve(cls.request)

    def test_result_feasible_and_optimal_cost(self) -> None:
        self.assertTrue(self.result.feasible, self.result.blocking_reasons)
        costs = [p.cost for p in self.result.ranked_plans]
        self.assertEqual(costs, sorted(costs))  # 方案按费用升序
        self.assertAlmostEqual(self.result.optimal.cost, 2.2, places=6)
        ids = set(self.result.optimal.action_ids)
        self.assertIn("quarantine:logo-outer", ids)
        self.assertIn("adopt:outer-alt:tree-approved:outer-plain", ids)

    def test_same_identifier_resolves_per_container(self) -> None:
        refs = self.result.analysis.references.locations
        by_referrer = {r.referrer_uid: r for r in refs}

        outer = by_referrer["outer-html"]
        inner = by_referrer["nested-html"]

        # 两条引用使用完全相同的标识 token cid:logo
        self.assertEqual(outer.token, "cid:logo")
        self.assertEqual(inner.token, "cid:logo")
        self.assertEqual(outer.identifier, "logo")
        self.assertEqual(inner.identifier, "logo")

        # 但作用域不同、目标不同、密级不同
        self.assertEqual(outer.scope_uid, "outer-related")
        self.assertEqual(inner.scope_uid, "nested-related")
        self.assertEqual(outer.target_uid, "logo-outer")
        self.assertEqual(inner.target_uid, "logo-inner")
        self.assertEqual(outer.target_level, Classification.CONFIDENTIAL.value)
        self.assertEqual(inner.target_level, Classification.PUBLIC.value)
        self.assertTrue(outer.resolved and inner.resolved)

        # 作用域映射键是 (容器, 标识)，不存在全局覆盖
        scope_map = self.result.analysis.references.scope_map
        self.assertEqual(scope_map[("outer-related", "logo")], "logo-outer")
        self.assertEqual(scope_map[("nested-related", "logo")], "logo-inner")

    def test_quarantine_decision_carries_label_and_reference_location(self) -> None:
        qs = {q.target_uid: q for q in self.result.quarantine_decisions}
        self.assertIn("logo-outer", qs)
        self.assertNotIn("logo-inner", qs)

        q = qs["logo-outer"]
        self.assertEqual(q.level, Classification.CONFIDENTIAL)
        self.assertIn("brand-asset", q.tags)
        self.assertEqual(q.part_class, "inline-resource")
        self.assertEqual(len(q.reference_locations), 1)
        ref = q.reference_locations[0]
        self.assertEqual(ref.referrer_uid, "outer-html")
        self.assertEqual(ref.scope_uid, "outer-related")
        self.assertEqual(ref.target_uid, "logo-outer")
        # 引用位置以可定位的路径串给出
        self.assertEqual(ref.referrer_path, "0.0.0.1")
        self.assertEqual(ref.target_path, "0.0.1")
        self.assertIn("html-client", q.affected_clients)

    def test_inner_public_logo_and_nested_mail_remain(self) -> None:
        out = self.result.outbound_tree
        self.assertIsNotNone(out.find("logo-inner"))
        self.assertIsNotNone(out.find("nested-msg"))
        self.assertIsNone(out.find("logo-outer"))  # 被隔离通知替换
        # 隔离通知是公开文本
        notices = self.result.optimal.outbound.notices
        self.assertTrue(notices)
        for notice_uid, original in notices.items():
            self.assertEqual(original, "logo-outer")
            node = out.find(notice_uid)
            self.assertIn("隔离通知", node.content)

    def test_every_client_reads_approved_body(self) -> None:
        for name, rr in self.result.optimal.verification.readability.items():
            self.assertTrue(rr.readable, f"{name}: {rr.reason}")
        self.assertEqual(
            set(self.result.adoption_decisions[0].readable_by),
            {"html-client", "text-only-client"},
        )

    def test_report_and_json_are_well_formed(self) -> None:
        text = render_text(self.result)
        self.assertIn("两个容器" if False else "内联引用位置", text)
        self.assertIn("logo-outer", text)
        self.assertIn("logo-inner", text)
        self.assertIn("机密", text)
        payload = json.loads(result_to_json(self.result))
        self.assertTrue(payload["feasible"])
        self.assertEqual(payload["ceiling"], "internal")
        # JSON 中引用位置同样保持容器级解析
        ref_targets = {
            (r["scope_uid"], r["target_uid"], r["target_level"])
            for r in payload["reference_locations"]
        }
        self.assertIn(("outer-related", "logo-outer", "confidential"), ref_targets)
        self.assertIn(("nested-related", "logo-inner", "public"), ref_targets)


if __name__ == "__main__":
    unittest.main(verbosity=2)
