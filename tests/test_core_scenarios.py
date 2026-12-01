"""正常场景与基本约束：干净邮件、附件隔离、等价正文采用、客户端可读性、收件方上限。"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import _support as S  # noqa: E402
from dlpdecision import (  # noqa: E402
    Classification as C,
    CostConfig,
    solve,
)
from dlpdecision.report import result_to_json  # noqa: E402


class CleanMessageTest(unittest.TestCase):
    def test_zero_violation_zero_cost_empty_plan(self) -> None:
        result = solve(S.clean_request())
        self.assertTrue(result.feasible, result.blocking_reasons)
        self.assertEqual(result.stats["violations"], 0)
        self.assertEqual(result.stats["catalog_actions"], 0)
        self.assertEqual(result.optimal.cost, 0.0)
        self.assertEqual(result.optimal.action_ids, ())
        self.assertEqual(result.quarantine_decisions, [])
        self.assertEqual(result.adoption_decisions, [])
        # 两个客户端都读到已批准正文
        read = result.optimal.verification.readability
        self.assertTrue(read["html-client"].readable)
        self.assertTrue(read["text-client"].readable)
        self.assertEqual(read["html-client"].selected_uid, "html")
        self.assertEqual(read["text-client"].selected_uid, "plain")
        # 输出树保留全部部分
        out = result.outbound_tree
        for uid in ("root", "alt", "plain", "html"):
            self.assertIsNotNone(out.find(uid))


class AttachmentQuarantineTest(unittest.TestCase):
    def test_quarantine_secret_attachment_with_label(self) -> None:
        result = solve(S.attachment_quarantine_request())
        self.assertTrue(result.feasible, result.blocking_reasons)
        self.assertEqual(len(result.quarantine_decisions), 1)
        q = result.quarantine_decisions[0]
        self.assertEqual(q.target_uid, "secret-pdf")
        self.assertEqual(q.level, C.SECRET)
        self.assertEqual(q.part_class, "attachment")
        self.assertEqual(q.part_name, "plan.pdf")
        self.assertIn("finance", q.tags)
        self.assertIn("quarterly", q.tags)
        self.assertEqual(q.affected_clients, ("saver",))
        self.assertEqual(q.reference_locations, ())  # 普通附件无内联引用
        # 费用即隔离默认费用
        self.assertAlmostEqual(result.optimal.cost, S.CostConfig().quarantine, places=6)
        # 外发结构中机密字节内容已不在树内，替换为公开通知
        out = result.outbound_tree
        self.assertIsNone(out.find("secret-pdf"))
        notice_uids = list(result.optimal.outbound.notices)
        self.assertEqual(len(notice_uids), 1)
        notice = out.find(notice_uids[0])
        self.assertIn("DLP", notice.content)
        # 分级复核：输出树无超许可部分
        ver = result.optimal.verification
        self.assertTrue(ver.compliant)
        self.assertEqual(ver.remaining_violations, [])

    def test_report_dict_json_safe(self) -> None:
        result = solve(S.attachment_quarantine_request())
        payload = json.loads(result_to_json(result))
        self.assertEqual(payload["quarantine_decisions"][0]["level"], "secret")
        self.assertEqual(payload["quarantine_decisions"][0]["tags"], ["finance", "quarterly"])
        self.assertTrue(payload["outbound"]["tree_uids"])


class AdoptExistingBodyTest(unittest.TestCase):
    def test_prefers_cheap_approved_sibling_and_all_clients_read(self) -> None:
        result = solve(S.adopt_existing_request())
        self.assertTrue(result.feasible, result.blocking_reasons)
        self.assertEqual(len(result.adoption_decisions), 1)
        ad = result.adoption_decisions[0]
        self.assertEqual(ad.target_uid, "body-alt")
        self.assertEqual(ad.carrier_uid, "approved-plain")
        self.assertEqual(ad.carrier_level, C.PUBLIC)
        self.assertAlmostEqual(ad.cost, CostConfig().adopt_existing, places=6)
        self.assertEqual(set(ad.readable_by), {"html-client", "text-client"})
        self.assertEqual(ad.not_readable_by, ())
        self.assertAlmostEqual(result.optimal.cost, CostConfig().adopt_existing, places=6)
        # 只有一个可行方案（目录中只有一个载体动作）
        self.assertEqual(len(result.ranked_plans), 1)
        # 输出结构：替代组被批准纯文本取代，机密 HTML 消失
        out = result.outbound_tree
        self.assertIsNone(out.find("body-alt"))
        self.assertIsNone(out.find("conf-html"))
        carrier = out.find("approved-plain")
        self.assertIsNotNone(carrier)
        self.assertTrue(carrier.approved)
        # html 客户端在组被收敛为纯文本后仍可渲染 text/plain
        rr = result.optimal.verification.readability["html-client"]
        self.assertTrue(rr.readable)
        self.assertEqual(rr.selected_uid, "approved-plain")


class CandidateBodyReadabilityTest(unittest.TestCase):
    def test_html_only_carrier_leaves_text_client_unreadable(self) -> None:
        # 候选是单个 HTML 正文；text-only 客户端只能渲染 text/plain，
        # 因此即使分级合规，C2（每种客户端读到已批准必需正文）不满足 -> 无解
        req = S.candidate_body_request(
            carrier=S.MimePart(
                uid="cand-html", media_type="text/html",
                content="<html>批准的公开 HTML</html>",
            ),
            client_can_render=frozenset({"text/html"}),
        )
        result = solve(req)
        self.assertFalse(result.feasible)
        codes = " ".join(result.blocking_reasons)
        self.assertIn("body_unreadable:text-only", codes)

    def test_approved_bundle_satisfies_heterogeneous_clients(self) -> None:
        req = S.candidate_body_request(carrier=S.approved_bundle_carrier())
        result = solve(req)
        self.assertTrue(result.feasible, result.blocking_reasons)
        ad = result.adoption_decisions[0]
        self.assertEqual(ad.carrier_uid, "approved-bundle")
        self.assertEqual(ad.carrier_level, C.PUBLIC)  # 候选载体分级正确回填
        self.assertEqual(set(ad.readable_by), {"html-only", "text-only"})
        # HTML 客户端选中 bundle-html，纯文本客户端选中 bundle-plain
        read = result.optimal.verification.readability
        self.assertEqual(read["html-only"].selected_uid, "bundle-html")
        self.assertEqual(read["text-only"].selected_uid, "bundle-plain")
        out = result.outbound_tree
        self.assertIsNotNone(out.find("approved-bundle"))
        self.assertIsNone(out.find("only-html"))
        self.assertAlmostEqual(result.optimal.cost, 1.0, places=6)

    def test_no_approved_equivalent_is_infeasible(self) -> None:
        req = S.adopt_existing_request()
        # 去掉树内批准标记与任何候选 -> 机密 HTML 所在组无批准正文
        req.tree.get("approved-plain").approved = False
        req.required_body = S.RequiredBodySpec(group_uid="body-alt", approved_uids=())
        result = solve(req)
        self.assertFalse(result.feasible)
        self.assertTrue(
            any("已批准等价正文" in reason for reason in result.blocking_reasons),
            result.blocking_reasons,
        )


class RecipientCeilingTest(unittest.TestCase):
    def test_strictest_recipient_binds(self) -> None:
        req = S.adopt_existing_request(ceiling=C.PUBLIC)
        # 增加一个更宽松的收件方；有效上限仍是 PUBLIC
        req.recipients = [
            S.RecipientPolicy("external-public", C.PUBLIC),
            S.RecipientPolicy("internal-partner", C.INTERNAL),
        ]
        result = solve(req)
        self.assertEqual(result.ceiling, C.PUBLIC)
        self.assertEqual(result.analysis.binding_recipient, "external-public")
        levels = {v.uid: v.level for v in result.analysis.violations}
        # approved-plain 是 PUBLIC 不违规；conf-html CONFIDENTIAL 违规
        self.assertIn("conf-html", levels)
        # 采用树内公开纯文本后可行
        self.assertTrue(result.feasible, result.blocking_reasons)

    def test_classification_aliases(self) -> None:
        self.assertEqual(C.parse("机密"), C.CONFIDENTIAL)
        self.assertEqual(C.parse("L4"), C.SECRET)
        self.assertTrue(C.INTERNAL.allows(C.PUBLIC))
        self.assertFalse(C.PUBLIC.allows(C.INTERNAL))


if __name__ == "__main__":
    unittest.main(verbosity=2)
