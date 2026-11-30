"""题面明确要求的边界与交错场景补强测试。"""

import unittest

try:  # `discover -s tests` 顶层导入 + python -I 场景的路径自举
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # type: ignore[no-redef]  # noqa: F401

from doc_boundary.changes import FailureCode
from doc_boundary.models import (
    AnnotationItem,
    AnnotationStatus,
    Classification,
    Span,
    SubmissionOutcome,
)
from doc_boundary.errors import UnknownAnchorError

try:
    from .synth import P3_TEXT, make_service, scope
except ImportError:  # `python3 -m unittest discover -s tests` 顶层导入模式
    from synth import P3_TEXT, make_service, scope


def anchor_for(view, fragment_id, text):
    for fragment in view.fragments:
        if fragment.fragment_id != fragment_id:
            continue
        for anchor_view in fragment.anchors:
            if anchor_view.visible_text == text:
                return anchor_view.anchor
    raise KeyError((fragment_id, text))


class SandwichedFailureTest(unittest.TestCase):
    def test_sandwiched_invalid_anchor_suspends_entire_batch(self):
        """三个锚点中间一个失效：整批挂起，首尾两个合法锚点也不合入。"""

        service = make_service()
        disclosure = service.create_disclosure(
            "alice",
            scope({"f1", "f2", "f3"}, Classification.CONFIDENTIAL),
        )
        view = service.reviewer_view(disclosure.disclosure_id, "alice")
        anchor_bravo = anchor_for(view, "f1", "bravo")
        anchor_f2 = anchor_for(view, "f2", P3_TEXT)
        charlie_anchor = None
        for fragment in view.fragments:
            if fragment.fragment_id == "f3":
                for anchor_view in fragment.anchors:
                    if anchor_view.visible_text == "charlie":
                        charlie_anchor = anchor_view.anchor
        self.assertIsNotNone(charlie_anchor)

        # 仅 p1 上调密级 -> f1 与 f3 的 p1 切片失效，f2 仍合法
        service.upgrade_classification(
            "p1", Classification.SECRET, "敏感词触发上调"
        )
        outcome, ack = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (
                AnnotationItem((anchor_bravo,), "位置一"),
                AnnotationItem((anchor_f2,), "位置二（仍合法）"),
                AnnotationItem((charlie_anchor,), "位置三"),
            ),
            batch_id="batch-sandwich",
        )
        self.assertIs(outcome, SubmissionOutcome.SUSPENDED)
        self.assertEqual(ack.status, AnnotationStatus.SUSPENDED)
        # 原子性：没有任何条目合入
        self.assertEqual(service.merged_annotations(), ())
        report = service.suspension_report("batch-sandwich")
        # 两个失效锚点，且失败原因只在内部报告中
        self.assertEqual(len(report.failures), 2)
        self.assertTrue(
            all(
                failure.code == FailureCode.CLASSIFICATION_BREACH
                for failure in report.failures
            )
        )
        # 内部报告保留了变更原因，外部响应没有
        self.assertIn("敏感词触发上调", report.reason_summary)
        self.assertNotIn("敏感词触发上调", ack.note)
        # 对外回显严格等于审核方自己提交的三个锚点
        self.assertEqual(
            set(ack.anchors),
            {anchor_bravo, anchor_f2, charlie_anchor},
        )
        self.assertNotIn("secret", ack.to_dict().__repr__())


class ExternalViewBoundaryTest(unittest.TestCase):
    def test_external_view_contains_no_internal_fields(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f1", "f2"}, Classification.SECRET)
        )
        view = service.reviewer_view(disclosure.disclosure_id, "alice")
        payload = view.to_dict()
        flat = repr(payload)
        # 内部节点编号、密级词、origin 令牌、span 数字结构均不得出现
        for leaked in ("p1", "p3", "origin", "internal", "secret",
                       "confidential", "node_id", "Span"):
            self.assertNotIn(leaked, flat)
        # 外部只看到片段编号、可见文本与不透明锚点
        ids = {fragment.fragment_id for fragment in view.fragments}
        self.assertEqual(ids, {"f1", "f2"})
        for fragment in view.fragments:
            for anchor_view in fragment.anchors:
                self.assertTrue(anchor_view.anchor.startswith("anc-"))

    def test_anchor_text_remains_stable_after_identity_replace(self):
        """同字替换后，新披露给同一审核方的锚点文本与首次一致；
        但两次披露的锚点值不同（披露轮次隔离）。"""

        service = make_service()
        first = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET),
            disclosure_id="disc-1",
        )
        first_view = service.reviewer_view("disc-1", "alice")
        first_anchor = anchor_for(first_view, "f1", "bravo")

        service.replace_text_identity("p1", "例行身份轮换")
        second = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET),
            disclosure_id="disc-2",
        )
        second_view = service.reviewer_view("disc-2", "alice")
        second_anchor = anchor_for(second_view, "f1", "bravo")
        # 文本稳定（同字），但新披露锚点不与旧披露共享编号
        self.assertEqual(
            first_view.fragments[0].text,
            second_view.fragments[0].text,
        )
        self.assertNotEqual(first_anchor, second_anchor)
        # 旧锚点在新披露里不可用
        with self.assertRaises(UnknownAnchorError):
            service.submit_annotation(
                "disc-2",
                "alice",
                (AnnotationItem((first_anchor,), "旧锚点已失效"),),
            )

    def test_re_submitting_known_anchor_after_clean_merge_is_idempotent_view(
        self,
    ):
        """同一披露内，同一审核方重复提交相同锚点均能受理。"""

        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        anchor = anchor_for(
            service.reviewer_view(disclosure.disclosure_id, "alice"),
            "f1",
            "bravo",
        )
        for _ in range(2):
            outcome, ack = service.submit_annotation(
                disclosure.disclosure_id,
                "alice",
                (AnnotationItem((anchor,), "重复但合法的意见"),),
            )
            self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
            self.assertEqual(ack.anchors, (anchor,))
        self.assertEqual(len(service.merged_annotations()), 2)


class MultiChangeChainTest(unittest.TestCase):
    def test_split_then_merge_then_upgrade_chain(self):
        """拆段 -> 合回 -> 密级上调的链式交错：同源定位与密级闸门联动。"""

        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f2"}, Classification.CONFIDENTIAL)
        )
        anchor = anchor_for(
            service.reviewer_view(disclosure.disclosure_id, "alice"),
            "f2",
            P3_TEXT,
        )
        # 修订1：p3 拆成两段；修订2：p2 与两段 p3 合并成一个大节点
        service.split_paragraph("p3", (8,), "先拆 p3")
        service.merge_paragraphs(
            ("p2", "p3--p0", "p3--p1"), "再整体合并"
        )
        merged_node = "p2+p3--p1"
        # 修订3：合并节点密级上调到 SECRET，超过天花板
        service.upgrade_classification(
            merged_node, Classification.SECRET, "合并后统一上调"
        )
        outcome, ack = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (AnnotationItem((anchor,), "链式变更后应挂起"),),
            batch_id="batch-chain",
        )
        self.assertIs(outcome, SubmissionOutcome.SUSPENDED)
        report = service.suspension_report("batch-chain")
        self.assertEqual(
            report.failures[0].code,
            FailureCode.CLASSIFICATION_BREACH,
        )
        self.assertEqual(report.failures[0].record_revision, 3)
        self.assertIn("合并后统一上调", report.reason_summary)
        # 同样的链但不上调 -> 同源仍可定位，正常合入
        service2 = make_service()
        disc2 = service2.create_disclosure(
            "bob", scope({"f2"}, Classification.CONFIDENTIAL),
            disclosure_id="disc-bob-chain",
        )
        anchor2 = anchor_for(
            service2.reviewer_view("disc-bob-chain", "bob"),
            "f2",
            P3_TEXT,
        )
        service2.split_paragraph("p3", (8,), "先拆 p3")
        service2.merge_paragraphs(
            ("p2", "p3--p0", "p3--p1"), "再整体合并"
        )
        outcome2, _ = service2.submit_annotation(
            "disc-bob-chain",
            "bob",
            (AnnotationItem((anchor2,), "链式变更后仍可定位"),),
        )
        self.assertIs(outcome2, SubmissionOutcome.ACCEPTED)
        merged = service2.merged_annotations()[0]
        # p3 原文偏移 p2 的 18 字符
        self.assertEqual(
            merged.targets,
            {"p2+p3--p1": (Span(18, 18 + len(P3_TEXT)),)},
        )


if __name__ == "__main__":
    unittest.main()
