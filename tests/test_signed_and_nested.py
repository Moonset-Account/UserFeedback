"""签名覆盖组整体替换、嵌套邮件单独打开、以及费用最优性/成本翻转。"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import _support as S  # noqa: E402
from dlpdecision import ActionKind, CostConfig, analyze, build_catalog, solve  # noqa: E402
from dlpdecision.solver import _pairwise_compatible  # noqa: E402


class SignedGroupTest(unittest.TestCase):
    def test_signed_group_only_whole_replacement_offered(self) -> None:
        result = solve(S.signed_request(with_copy=True))
        self.assertTrue(result.feasible, result.blocking_reasons)

        kinds = [(a.kind, a.target_uid, a.candidate_id) for a in result.catalog.actions]
        # 目录中只有一个动作：整组替换；绝不为组内 pdf/body 生成隔离/采用
        self.assertEqual(len(result.catalog.actions), 1)
        action = result.catalog.actions[0]
        self.assertEqual(action.kind, ActionKind.REPLACE_SIGNED)
        self.assertEqual(action.target_uid, "signed-env")
        self.assertEqual(action.candidate_id, "pub-copy-1")

        self.assertAlmostEqual(result.optimal.cost, 5.0, places=6)
        sr = result.signed_replacements[0]
        self.assertEqual(sr.unit_id, "signed:signed-env")
        self.assertEqual(sr.envelope_uid, "signed-env")
        self.assertEqual(sr.copy_id, "pub-copy-1")
        self.assertIn("sign-viewer", sr.affected_clients)

        # 输出结构：整个 signed 信封（含旧签名与违规内容）被公共副本取代
        out = result.outbound_tree
        for uid in ("signed-env", "signed-group", "signed-body", "signed-pdf", "signature"):
            self.assertIsNone(out.find(uid), f"{uid} 应已随签名组整体移除")
        self.assertIsNotNone(out.find("public-copy-root"))
        self.assertIsNotNone(out.find("copy-body"))
        # 复核通过：分级合规 + 客户端经公共副本读到必需正文
        ver = result.optimal.verification
        self.assertTrue(ver.compliant)
        self.assertTrue(ver.readability["sign-viewer"].readable)
        self.assertEqual(ver.readability["sign-viewer"].selected_uid, "copy-body")

    def test_signed_group_without_copy_is_blocking_at_catalog_level(self) -> None:
        result = solve(S.signed_request(with_copy=False))
        self.assertFalse(result.feasible)
        self.assertTrue(
            any("公共副本" in p for p in result.catalog.problems),
            result.catalog.problems,
        )
        # 没有任何可覆盖签名组违规的动作
        self.assertEqual(result.catalog.actions, [])
        self.assertTrue(any("签名覆盖组" in r for r in result.blocking_reasons))


class NestedMessageTradeoffTest(unittest.TestCase):
    def test_inner_adopt_cheaper_than_whole_nested_quarantine(self) -> None:
        result = solve(S.nested_tradeoff_request())
        self.assertTrue(result.feasible, result.blocking_reasons)

        summaries = result.ranked_plans
        self.assertEqual(len(summaries), 2)  # 内部采用 / 整封隔离 两个可行方案
        costs = [p.cost for p in summaries]
        self.assertEqual(costs, sorted(costs))
        # 默认费用：树内采用 0.2 < 整封隔离 2.0
        self.assertAlmostEqual(summaries[0].cost, 0.2, places=6)
        self.assertEqual(
            summaries[0].action_ids,
            ("adopt:inner-alt:tree-approved:inner-plain",),
        )
        self.assertAlmostEqual(summaries[1].cost, 2.0, places=6)
        self.assertEqual(
            summaries[1].action_ids,
            ("quarantine-nested-message:nested-msg",),
        )

        # 最优方案的决定明细
        self.assertEqual(len(result.adoption_decisions), 1)
        ad = result.adoption_decisions[0]
        self.assertEqual(ad.target_uid, "inner-alt")
        self.assertEqual(ad.carrier_uid, "inner-plain")
        # 外层必需正文客户端仍可读（未受内层处置影响）；opener 偏好 HTML，
        # 而 outer-html 与 outer-plain 都标记为已批准，故选中 outer-html
        read = result.optimal.verification.readability
        self.assertTrue(read["opener"].readable)
        self.assertEqual(read["opener"].selected_uid, "outer-html")

        # 输出树：内层机密 HTML 被批准 plain 取代；嵌套邮件外壳仍在
        out = result.outbound_tree
        self.assertIsNone(out.find("inner-conf-html"))
        self.assertIsNotNone(out.find("inner-plain"))
        self.assertIsNotNone(out.find("nested-msg"))

    def test_cost_config_flips_choice_to_whole_quarantine(self) -> None:
        # 让整封隔离极便宜、树内采用变贵 -> 最优解翻转为整封隔离
        costs = CostConfig(quarantine=0.1, adopt_existing=5.0,
                           adopt_candidate=1.0, replace_signed=5.0)
        result = solve(S.nested_tradeoff_request(costs=costs))
        self.assertTrue(result.feasible, result.blocking_reasons)
        self.assertEqual(
            result.optimal.action_ids,
            ("quarantine-nested-message:nested-msg",),
        )
        self.assertAlmostEqual(result.optimal.cost, 0.1, places=6)
        q = result.quarantine_decisions[0]
        self.assertEqual(q.part_class, "nested-message")
        self.assertEqual(q.target_uid, "nested-msg")
        # 隔离决定关联到内部违规的引用/标签汇总
        self.assertIn("nested-confidential", q.tags)
        # 输出树中整封嵌套邮件被通知替换，外层正文完好
        out = result.outbound_tree
        self.assertIsNone(out.find("nested-msg"))
        self.assertIsNotNone(out.find("outer-plain"))
        notice = out.find(list(result.optimal.outbound.notices)[0])
        self.assertIn("DLP", notice.content)

    def test_overlapping_actions_are_never_combined(self) -> None:
        # 直接验证兼容谓词：内层 adopt 目标是嵌套邮件目标的后代，不能同选
        req = S.nested_tradeoff_request()
        analysis = analyze(req)
        catalog = build_catalog(req, analysis)
        adopt = next(a for a in catalog.actions if a.kind == ActionKind.ADOPT_BODY)
        qnest = next(a for a in catalog.actions if a.id.startswith("quarantine-nested"))
        self.assertFalse(_pairwise_compatible(req, [adopt], qnest))
        self.assertTrue(_pairwise_compatible(req, [], adopt))


class NestedSignedWithoutCopyTest(unittest.TestCase):
    def test_whole_nested_quarantine_resolves_unsigned_replaceable_group(self) -> None:
        req = S.nested_signed_no_copy_request()
        result = solve(req)
        # 目录记录了“签名组无公共副本”的结构性问题，但整封嵌套邮件隔离
        # 是题面允许的“隔离附件”处置，仍可得到合规结构
        self.assertTrue(
            any("公共副本" in p for p in result.catalog.problems),
        )
        self.assertTrue(result.feasible, result.blocking_reasons)
        self.assertEqual(len(result.quarantine_decisions), 1)
        q = result.quarantine_decisions[0]
        self.assertEqual(q.part_class, "nested-message")
        self.assertEqual(q.target_uid, "nested-msg")
        # 全部违规随整封隔离被覆盖，复核无剩余违规
        self.assertTrue(result.optimal.verification.compliant)
        self.assertEqual(result.optimal.verification.remaining_violations, [])
        # 外层客户端仍读到已批准必需正文
        rr = result.optimal.verification.readability["opener"]
        self.assertTrue(rr.readable)
        self.assertEqual(rr.selected_uid, "outer-plain")
        out = result.outbound_tree
        for uid in ("nested-msg", "nested-signed-env", "nested-signed-body"):
            self.assertIsNone(out.find(uid))
        self.assertIsNotNone(out.find("outer-plain"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
