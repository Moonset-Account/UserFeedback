import unittest

try:  # `discover -s tests` 顶层导入 + python -I 场景的路径自举
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # type: ignore[no-redef]  # noqa: F401

from doc_boundary.errors import (
    AccessDeniedError,
    UnknownAnchorError,
    ValidationError,
)
from doc_boundary.models import (
    AnnotationItem,
    AnnotationStatus,
    Classification,
    ExternalAck,
    MergedAnnotation,
    Span,
    SubmissionOutcome,
)
from doc_boundary.changes import FailureCode

try:
    from .synth import (
        P1_TEXT,
        P3_TEXT,
        make_service,
        scope,
    )
except ImportError:  # `python3 -m unittest discover -s tests` 顶层导入模式
    from synth import (
        P1_TEXT,
        P3_TEXT,
        make_service,
        scope,
    )


def anchor_for(view, fragment_id, text):
    """从审核方视图里按可见文本找锚点（模拟外部只持有不透明锚点）。"""

    for fragment in view.fragments:
        if fragment.fragment_id != fragment_id:
            continue
        for anchor_view in fragment.anchors:
            if anchor_view.visible_text == text:
                return anchor_view.anchor
    raise KeyError((fragment_id, text))


class DisclosureIsolationTest(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def test_anchor_stable_but_isolated_between_reviewers(self):
        d_alice = self.service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        d_bob = self.service.create_disclosure(
            "bob", scope({"f1"}, Classification.SECRET)
        )
        view_a = self.service.reviewer_view(d_alice.disclosure_id, "alice")
        view_b = self.service.reviewer_view(d_bob.disclosure_id, "bob")
        anchor_a = anchor_for(view_a, "f1", "bravo")
        anchor_b = anchor_for(view_b, "f1", "bravo")
        # 同位置同文本，两个审核方拿到的锚点必须不同
        self.assertNotEqual(anchor_a, anchor_b)
        # 同一披露内重复获取稳定
        view_a2 = self.service.reviewer_view(d_alice.disclosure_id, "alice")
        self.assertEqual(
            anchor_a, anchor_for(view_a2, "f1", "bravo")
        )
        # 锚点与对外视图不得泄露内部编号
        payload = view_a.to_dict()
        flat = repr(payload)
        self.assertNotIn("p1", flat)
        self.assertNotIn("internal", flat)
        self.assertNotIn("confidential", flat)

    def test_reviewer_cannot_open_other_disclosure(self):
        d_alice = self.service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        with self.assertRaises(AccessDeniedError):
            self.service.reviewer_view(d_alice.disclosure_id, "bob")

    def test_scope_enforced_at_disclosure_time(self):
        # f1 位于 p1（internal），天花板 public 不可披露
        with self.assertRaises(AccessDeniedError):
            self.service.create_disclosure(
                "carol", scope({"f1"}, Classification.PUBLIC)
            )
        # 未知片段直接校验失败
        with self.assertRaises(ValidationError):
            self.service.create_disclosure(
                "carol", scope({"nope"}, Classification.SECRET)
            )

    def test_foreign_anchor_rejected_not_suspended(self):
        d_alice = self.service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        d_bob = self.service.create_disclosure(
            "bob", scope({"f1"}, Classification.SECRET)
        )
        bob_anchor = anchor_for(
            self.service.reviewer_view(d_bob.disclosure_id, "bob"),
            "f1",
            "bravo",
        )
        # alice 提交 bob 的锚点 -> 未知锚点，直接拒绝而非挂起
        with self.assertRaises(UnknownAnchorError):
            self.service.submit_annotation(
                d_alice.disclosure_id,
                "alice",
                (AnnotationItem((bob_anchor,), "冒用锚点"),),
            )


class HappyPathMergeTest(unittest.TestCase):
    def setUp(self):
        self.service = make_service()
        self.disclosure = self.service.create_disclosure(
            "alice",
            scope({"f1", "f2", "f3"}, Classification.SECRET),
        )
        self.view = self.service.reviewer_view(
            self.disclosure.disclosure_id, "alice"
        )

    def test_multi_position_batch_merges_to_internal_locations(self):
        anchor_bravo = anchor_for(self.view, "f1", "bravo")
        anchor_f2 = anchor_for(self.view, "f2", P3_TEXT)
        outcome, ack = self.service.submit_annotation(
            self.disclosure.disclosure_id,
            "alice",
            (
                AnnotationItem((anchor_bravo,), "措辞建议一"),
                AnnotationItem((anchor_bravo, anchor_f2), "跨片段关联批注"),
            ),
            batch_id="batch-1",
        )
        self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
        self.assertEqual(ack.status, AnnotationStatus.MERGED)
        self.assertIsInstance(ack, ExternalAck)
        # 对外回显只含审核方自己用过的锚点
        self.assertEqual(
            set(ack.anchors), {anchor_bravo, anchor_f2}
        )
        merged = self.service.merged_annotations()
        self.assertEqual(len(merged), 2)
        first, second = merged
        self.assertIsInstance(first, MergedAnnotation)
        # 内部位置指向真实节点与区间
        self.assertEqual(first.targets, {"p1": (Span(6, 11),)})
        self.assertEqual(second.targets["p1"], (Span(6, 11),))
        self.assertEqual(
            second.targets["p3"], (Span(0, len(P3_TEXT)),)
        )
        # 合入结果对外只给锚点，内部定位不出现在 external_anchors
        self.assertEqual(first.external_anchors(), (anchor_bravo,))
        self.assertEqual(
            self.service.get_batch("batch-1").status,
            AnnotationStatus.MERGED,
        )

    def test_cross_node_fragment_merges_with_two_parts(self):
        # f3 跨 p1/p3，对应两个锚点位置
        anchors = [
            av.anchor
            for fv in self.view.fragments
            if fv.fragment_id == "f3"
            for av in fv.anchors
        ]
        self.assertEqual(len(anchors), 2)
        outcome, _ = self.service.submit_annotation(
            self.disclosure.disclosure_id,
            "alice",
            (AnnotationItem(tuple(anchors), "跨节点批注"),),
        )
        self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
        merged = self.service.merged_annotations()[0]
        self.assertEqual(
            merged.targets,
            {
                "p1": (Span(12, 19),),
                "p3": (Span(0, 4),),
            },
        )


class SplitRelocationTest(unittest.TestCase):
    def test_annotation_relocates_after_split(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        anchor = anchor_for(
            service.reviewer_view(disclosure.disclosure_id, "alice"),
            "f1",
            "bravo",
        )
        # 在 bravo 与 charlie 之间切（位置 11），bravo 完整落在前段
        record = service.split_paragraph("p1", (11,), "拆段修订")
        self.assertEqual(service.current_revision, 1)
        self.assertEqual(record.source_node, "p1")
        graph = service.current_graph()
        self.assertEqual(
            [node.node_id for node in graph.nodes],
            ["p1--p0", "p1--p1", "p2", "p3"],
        )
        outcome, ack = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (AnnotationItem((anchor,), "拆后仍可定位"),),
        )
        self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
        merged = service.merged_annotations()[0]
        # "bravo" 位于前段 [6,11)
        self.assertEqual(
            merged.targets, {"p1--p0": (Span(6, 11),)}
        )
        self.assertEqual(merged.merged_revision, 1)

    def test_anchor_crossing_split_boundary_relocates_to_both_nodes(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f3"}, Classification.SECRET)
        )
        view = service.reviewer_view(disclosure.disclosure_id, "alice")
        anchor_charlie = anchor_for(view, "f3", "charlie")
        # 从 charlie 中间切开（p1 内位置 15）
        service.split_paragraph("p1", (15,), "跨锚点拆段")
        outcome, _ = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (AnnotationItem((anchor_charlie,), "跨切分点"),),
        )
        self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
        merged = service.merged_annotations()[0]
        # charlie 原区间 [12,19) -> 前段 [12,15) + 后段 [0,4)
        self.assertEqual(
            merged.targets,
            {
                "p1--p0": (Span(12, 15),),
                "p1--p1": (Span(0, 4),),
            },
        )


class MergeRelocationTest(unittest.TestCase):
    def test_annotation_relocates_after_merge(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f2"}, Classification.SECRET)
        )
        anchor = anchor_for(
            service.reviewer_view(disclosure.disclosure_id, "alice"),
            "f2",
            P3_TEXT,
        )
        # p2(18) + p3(16) 合并；p3 内容在新节点中偏移 18
        service.merge_paragraphs(("p2", "p3"), "合并相邻段落")
        outcome, _ = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (AnnotationItem((anchor,), "合并后定位"),),
        )
        self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
        merged = service.merged_annotations()[0]
        self.assertEqual(
            merged.targets,
            {"p2+p3": (Span(18, 18 + len(P3_TEXT)),)},
        )

    def test_merge_rejects_non_adjacent(self):
        service = make_service()
        with self.assertRaises(ValidationError):
            service.merge_paragraphs(("p1", "p3"), "非相邻")


class ReplaceRelocationTest(unittest.TestCase):
    def test_same_text_replacement_keeps_annotation(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        anchor = anchor_for(
            service.reviewer_view(disclosure.disclosure_id, "alice"),
            "f1",
            "bravo",
        )
        service.replace_text_identity("p1", "同字重发身份")
        # 文本一致、身份已换
        node = service.current_graph().node("p1--r1")
        self.assertEqual(node.text, P1_TEXT)
        outcome, _ = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (AnnotationItem((anchor,), "同源仍有效"),),
        )
        self.assertIs(outcome, SubmissionOutcome.ACCEPTED)
        merged = service.merged_annotations()[0]
        self.assertEqual(
            merged.targets, {"p1--r1": (Span(6, 11),)}
        )


class AtomicSuspensionTest(unittest.TestCase):
    def test_one_dead_anchor_suspends_whole_batch_with_internal_reasons(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice",
            scope({"f1", "f2"}, Classification.CONFIDENTIAL),
        )
        view = service.reviewer_view(disclosure.disclosure_id, "alice")
        anchor_bravo = anchor_for(view, "f1", "bravo")
        anchor_f2 = anchor_for(view, "f2", P3_TEXT)
        # p1 密级上调到 SECRET，超过 alice 的 CONFIDENTIAL 天花板
        service.upgrade_classification(
            "p1", Classification.SECRET, "密级上调"
        )
        outcome, ack = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (
                AnnotationItem((anchor_bravo,), "受密级影响"),
                AnnotationItem((anchor_f2,), "本来仍然合法"),
            ),
            batch_id="batch-sus",
        )
        # 整批挂起：合法的那条也不许合入
        self.assertIs(outcome, SubmissionOutcome.SUSPENDED)
        self.assertEqual(ack.status, AnnotationStatus.SUSPENDED)
        self.assertEqual(service.merged_annotations(), ())
        self.assertEqual(
            service.get_batch("batch-sus").status,
            AnnotationStatus.SUSPENDED,
        )
        # 对外响应只含其已知锚点，且不含失效原因/内部编号
        self.assertEqual(set(ack.anchors), {anchor_bravo, anchor_f2})
        external = ack.to_dict()
        self.assertNotIn("p1", repr(external))
        self.assertNotIn("classification_breach", repr(external))
        self.assertNotIn("secret", repr(external))
        # 内部复查可拿到逐锚点变更原因
        report = service.suspension_report("batch-sus")
        self.assertEqual(len(report.failures), 1)
        failure = report.failures[0]
        self.assertEqual(
            failure.code, FailureCode.CLASSIFICATION_BREACH
        )
        self.assertEqual(failure.record_revision, 1)
        self.assertIn("p1", failure.detail)
        self.assertIn("变更", report.reason_summary)

    def test_suspension_report_unknown_batch(self):
        service = make_service()
        with self.assertRaises(ValidationError):
            service.suspension_report("nope")


class InterleavingTest(unittest.TestCase):
    def test_two_reviewers_interleave_across_revisions(self):
        service = make_service()
        d_alice = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET),
            disclosure_id="disc-alice",
        )
        d_bob = service.create_disclosure(
            "bob", scope({"f2"}, Classification.SECRET),
            disclosure_id="disc-bob",
        )
        anchor_alice = anchor_for(
            service.reviewer_view("disc-alice", "alice"), "f1", "bravo"
        )
        anchor_bob = anchor_for(
            service.reviewer_view("disc-bob", "bob"), "f2", P3_TEXT
        )

        # 修订 1：拆 p1；修订 2：合并 p2+p3；修订 3：p3 身份同字替换
        service.split_paragraph("p1", (11,), "第一轮拆段")
        service.merge_paragraphs(("p2", "p3"), "第二轮合并")
        service.replace_text_identity("p2+p3", "第三轮同字替换")
        self.assertEqual(service.current_revision, 3)

        # alice 的锚点经拆段仍合法
        outcome_a, ack_a = service.submit_annotation(
            "disc-alice",
            "alice",
            (AnnotationItem((anchor_alice,), "alice 意见"),),
        )
        self.assertIs(outcome_a, SubmissionOutcome.ACCEPTED)
        self.assertEqual(
            service.merged_annotations()[0].targets,
            {"p1--p0": (Span(6, 11),)},
        )

        # bob 的锚点经合并 + 同字替换仍同源合法
        outcome_b, ack_b = service.submit_annotation(
            "disc-bob",
            "bob",
            (AnnotationItem((anchor_bob,), "bob 意见"),),
        )
        self.assertIs(outcome_b, SubmissionOutcome.ACCEPTED)
        target_node = "p2+p3--r3"
        self.assertEqual(
            service.merged_annotations()[1].targets,
            {target_node: (Span(18, 18 + len(P3_TEXT)),)},
        )
        # 两个审核方互不可见对方锚点
        self.assertNotIn(anchor_bob, ack_a.anchors)
        self.assertNotIn(anchor_alice, ack_b.anchors)

    def test_reviewer_scope_cannot_reference_fragment_outside_scope(self):
        service = make_service()
        d_bob = service.create_disclosure(
            "bob", scope({"f2"}, Classification.SECRET),
            disclosure_id="disc-bob-2",
        )
        d_alice = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET),
            disclosure_id="disc-alice-2",
        )
        alice_anchor = anchor_for(
            service.reviewer_view("disc-alice-2", "alice"),
            "f1",
            "bravo",
        )
        # bob 的披露里没有 f1 的锚点，提交即被拒
        with self.assertRaises(UnknownAnchorError):
            service.submit_annotation(
                "disc-bob-2",
                "bob",
                (AnnotationItem((alice_anchor,), "越界引用"),),
            )


class ServiceGuardTest(unittest.TestCase):
    def test_seed_only_once(self):
        service = make_service()
        with self.assertRaises(ValidationError):
            service.seed((), ())

    def test_unseeded_service_rejects_operations(self):
        from doc_boundary.service import BoundaryService

        service = BoundaryService()
        with self.assertRaises(ValidationError):
            service.create_disclosure("x", scope({"f1"}, Classification.PUBLIC))

    def test_empty_batch_rejected(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f1"}, Classification.SECRET)
        )
        with self.assertRaises(ValidationError):
            service.submit_annotation(
                disclosure.disclosure_id, "alice", ()
            )

    def test_split_validation(self):
        service = make_service()
        with self.assertRaises(ValidationError):
            service.split_paragraph("p1", (0,), "切在起点")
        with self.assertRaises(ValidationError):
            service.split_paragraph("p1", (len(P1_TEXT),), "切在终点")
        with self.assertRaises(ValidationError):
            service.split_paragraph("p1", (5, 3), "逆序")

    def test_upgrade_must_be_higher(self):
        service = make_service()
        with self.assertRaises(ValidationError):
            service.upgrade_classification(
                "p3", Classification.PUBLIC, "同级不是上调"
            )

    def test_replace_with_upgrade_breach_suspends(self):
        service = make_service()
        disclosure = service.create_disclosure(
            "alice", scope({"f1"}, Classification.CONFIDENTIAL)
        )
        anchor = anchor_for(
            service.reviewer_view(disclosure.disclosure_id, "alice"),
            "f1",
            "bravo",
        )
        # 同字替换同时把密级抬到 SECRET
        service.replace_text_identity(
            "p1", "替换并上调",
            new_classification=Classification.SECRET,
        )
        outcome, ack = service.submit_annotation(
            disclosure.disclosure_id,
            "alice",
            (AnnotationItem((anchor,), "应挂起"),),
        )
        self.assertIs(outcome, SubmissionOutcome.SUSPENDED)
        report = service.suspension_report(
            service._suspensions and next(iter(service._suspensions))
        )
        self.assertEqual(
            report.failures[0].code,
            FailureCode.CLASSIFICATION_BREACH,
        )
        self.assertEqual(ack.status, AnnotationStatus.SUSPENDED)


if __name__ == "__main__":
    unittest.main()
