"""优化器性质与报告边界：多替代正文、确定性、无解报告、方案排序证据。"""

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
    ClientBehavior,
    DecisionRequest,
    MimePart,
    MimeTree,
    RecipientPolicy,
    solve,
)
from dlpdecision.report import render_text, result_to_json  # noqa: E402


def _three_alternative_request() -> DecisionRequest:
    plain = MimePart(uid="plain", media_type="text/plain",
                     content="已批准公开纯文本（必需正文）。", approved=True)
    richtext = MimePart(uid="richtext", media_type="text/richtext",
                        content="机密富文本替代正文", )
    html = MimePart(uid="html", media_type="text/html",
                    content="<html>机密 HTML 替代正文</html>")
    alt = MimePart(
        uid="alt", media_type="multipart/alternative",
        headers={"Content-Type": 'multipart/alternative; boundary="a"'},
        children=[plain, richtext, html],
    )
    root = MimePart(uid="root", media_type="multipart/mixed", children=[alt])
    return DecisionRequest(
        tree=MimeTree(root),
        levels={"root": C.INTERNAL, "alt": C.INTERNAL, "plain": C.PUBLIC,
                "richtext": C.CONFIDENTIAL, "html": C.CONFIDENTIAL},
        recipients=[RecipientPolicy("r", C.INTERNAL)],
        clients=[
            ClientBehavior("rich-client", displays=frozenset({"html", "richtext"}),
                           can_render=frozenset({"text/html", "text/plain", "text/richtext"}),
                           prefer=("text/html", "text/richtext", "text/plain")),
            ClientBehavior("plain-client", displays=frozenset({"plain"}),
                           can_render=frozenset({"text/plain"}), prefer=("text/plain",)),
        ],
        required_body=S.RequiredBodySpec(group_uid="alt"),
    )


class OptimizationPropertyTest(unittest.TestCase):
    def test_three_alternatives_collapse_to_approved_one(self) -> None:
        result = solve(_three_alternative_request())
        self.assertTrue(result.feasible, result.blocking_reasons)
        self.assertEqual(len(result.adoption_decisions), 1)
        self.assertEqual(result.adoption_decisions[0].carrier_uid, "plain")
        out = result.outbound_tree
        self.assertIsNone(out.find("html"))
        self.assertIsNone(out.find("richtext"))
        self.assertIsNotNone(out.find("plain"))
        read = result.optimal.verification.readability
        self.assertTrue(read["rich-client"].readable)  # 回退到可渲染的纯文本
        self.assertTrue(read["plain-client"].readable)

    def test_solve_is_deterministic(self) -> None:
        req = S.nested_tradeoff_request()
        r1 = solve(req)
        r2 = solve(req)
        self.assertEqual(r1.optimal.action_ids, r2.optimal.action_ids)
        self.assertEqual(r1.optimal.cost, r2.optimal.cost)
        self.assertEqual(
            [p.action_ids for p in r1.ranked_plans],
            [p.action_ids for p in r2.ranked_plans],
        )
        # JSON 可序列化且两次结果一致
        j1 = json.loads(result_to_json(r1))
        j2 = json.loads(result_to_json(r2))
        self.assertEqual(j1["selected_action_ids"], j2["selected_action_ids"])
        self.assertEqual(j1["total_cost"], j2["total_cost"])

    def test_ranked_plans_are_all_feasible_and_sorted(self) -> None:
        result = solve(S.nested_tradeoff_request())
        costs = [p.cost for p in result.ranked_plans]
        self.assertEqual(costs, sorted(costs))
        self.assertEqual(result.ranked_plans[0].action_ids, result.optimal.action_ids)
        # 最优费用严格小于次优（默认成本下 0.2 < 2.0）
        self.assertLess(result.ranked_plans[0].cost, result.ranked_plans[1].cost)

    def test_infeasible_text_report_lists_blocking_reasons(self) -> None:
        result = solve(S.signed_request(with_copy=False))
        self.assertFalse(result.feasible)
        text = render_text(result)
        self.assertIn("不存在满足全部约束的合规外发结构", text)
        self.assertIn("公共副本", text)
        payload = json.loads(result_to_json(result))
        self.assertFalse(payload["feasible"])
        self.assertTrue(payload["blocking_reasons"])
        self.assertEqual(payload["quarantine_decisions"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
