import unittest

try:  # `discover -s tests` 顶层导入 + python -I 场景的路径自举
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # type: ignore[no-redef]  # noqa: F401

from doc_boundary.changes import (
    ChangeLog,
    FailureCode,
    MergeRecord,
    ReplaceRecord,
    SplitRecord,
    UpgradeRecord,
    relocate_anchor,
)
from doc_boundary.errors import ValidationError
from doc_boundary.models import (
    Classification,
    FragmentPart,
    ParagraphGraph,
    ParagraphNode,
    PublicFragment,
    Span,
)

try:
    from .synth import make_node
except ImportError:  # `python3 -m unittest discover -s tests` 顶层导入模式
    from synth import make_node


def graph(nodes):
    return ParagraphGraph(0, nodes)


class RecordValidationTest(unittest.TestCase):
    def test_split_cuts_must_cover_node(self):
        with self.assertRaises(ValidationError):
            SplitRecord(
                revision=1,
                reason="x",
                source_node="p1",
                new_node_ids=("a", "b"),
                cut_spans=(Span(1, 3), Span(3, 5)),  # 没从 0 开始
            )

    def test_split_cuts_must_be_contiguous(self):
        with self.assertRaises(ValidationError):
            SplitRecord(
                revision=1,
                reason="x",
                source_node="p1",
                new_node_ids=("a", "b", "c"),
                cut_spans=(Span(0, 2), Span(3, 4), Span(4, 5)),
            )

    def test_merge_needs_two_sources_and_no_id_reuse(self):
        with self.assertRaises(ValidationError):
            MergeRecord(1, "x", ("a",), "c")
        with self.assertRaises(ValidationError):
            MergeRecord(1, "x", ("a", "b"), "a")

    def test_upgrade_must_go_upward(self):
        with self.assertRaises(ValidationError):
            UpgradeRecord(
                1, "x", "p1", "confidential", "internal"
            )
        record = UpgradeRecord(1, "x", "p1", "internal", "secret")
        self.assertEqual(record.node_id, "p1")

    def test_replace_requires_pairs(self):
        with self.assertRaises(ValidationError):
            ReplaceRecord(1, "x", (), (("o1", "n1"),))
        with self.assertRaises(ValidationError):
            ReplaceRecord(1, "x", (("a", "b"),), ())

    def test_change_log_must_be_monotonic(self):
        log = ChangeLog()
        log = log.append(SplitRecord(
            1, "x", "p", ("a",), (Span(0, 1),)
        ))
        with self.assertRaises(ValidationError):
            log.append(SplitRecord(
                1, "y", "p", ("a",), (Span(0, 1),)
            ))
        self.assertEqual(len(log.between(0, 1)), 1)
        self.assertEqual(log.between(1, 1), ())


class RelocateSplitTest(unittest.TestCase):
    def setUp(self):
        # 基线：单个 10 字符节点
        self.base = graph((make_node("p", "0123456789"),))
        self.fragment = PublicFragment(
            "f", (FragmentPart("p", Span(2, 7)),)
        )
        self.split = SplitRecord(
            revision=1,
            reason="拆段",
            source_node="p",
            new_node_ids=("p-a", "p-b"),
            cut_spans=(Span(0, 5), Span(5, 10)),
        )
        # 拆后的图
        old = self.base.node("p")
        self.current = ParagraphGraph(
            1,
            (
                make_node("p-a", old.text[:5], origin_prefix="p"),
                make_node("p-b", old.text[5:], origin_prefix="p"),
            ),
        )
        # 手工对齐 origins，使 p-a/p-b 继承 p 的令牌
        nodes = list(self.current.nodes)
        nodes[0] = type(nodes[0])(
            "p-a", old.text[:5], Classification.INTERNAL, old.origins[:5]
        )
        nodes[1] = type(nodes[1])(
            "p-b", old.text[5:], Classification.INTERNAL, old.origins[5:]
        )
        self.current = ParagraphGraph(1, tuple(nodes))
        self.current_fragment = PublicFragment(
            "f",
            (
                FragmentPart("p-a", Span(2, 5)),
                FragmentPart("p-b", Span(0, 2)),
            ),
        )

    def test_anchor_split_across_boundary(self):
        result = relocate_anchor(
            anchor="anc-x",
            fragment_id="f",
            baseline_parts=self.fragment.parts,
            baseline_graph=self.base,
            current_graph=self.current,
            records=(self.split,),
            current_fragment=self.current_fragment,
            max_classification=Classification.SECRET.value,
            graphs_before={1: self.base},
        )
        self.assertTrue(result.ok, msg=result.failure)
        self.assertEqual(
            result.parts,
            (
                FragmentPart("p-a", Span(2, 5)),
                FragmentPart("p-b", Span(0, 2)),
            ),
        )

    def test_anchor_inside_one_side(self):
        fragment = PublicFragment("f", (FragmentPart("p", Span(0, 3)),))
        current_fragment = PublicFragment(
            "f", (FragmentPart("p-a", Span(0, 3)),)
        )
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, self.current,
            (self.split,), current_fragment,
            Classification.SECRET.value, {1: self.base},
        )
        self.assertTrue(result.ok, msg=result.failure)
        self.assertEqual(
            result.parts, (FragmentPart("p-a", Span(0, 3)),)
        )


class RelocateMergeTest(unittest.TestCase):
    def setUp(self):
        self.base = graph(
            (make_node("a", "abc"), make_node("b", "defgh"))
        )
        node_a, node_b = self.base.node("a"), self.base.node("b")
        merged_origins = node_a.origins + node_b.origins
        self.current = ParagraphGraph(
            1,
            (
                ParagraphNode(
                    "c",
                    "abcdefgh",
                    Classification.INTERNAL,
                    merged_origins,
                ),
            ),
        )
        self.merge = MergeRecord(1, "合并", ("a", "b"), "c")
        self.fragment = PublicFragment(
            "f",
            (
                FragmentPart("a", Span(1, 3)),
                FragmentPart("b", Span(0, 2)),
            ),
        )
        self.current_fragment = PublicFragment(
            "f",
            (
                FragmentPart("c", Span(1, 3)),
                FragmentPart("c", Span(3, 5)),
            ),
        )

    def test_offsets_and_adjacent_parts_grouped(self):
        result = relocate_anchor(
            "anc-x", "f", self.fragment.parts, self.base, self.current,
            (self.merge,), self.current_fragment,
            Classification.SECRET.value, {1: self.base},
        )
        self.assertTrue(result.ok, msg=result.failure)
        # [1,3) 与 [3,5) 相邻，应合并成 [1,5)
        self.assertEqual(result.parts, (FragmentPart("c", Span(1, 5)),))


class RelocateReplaceTest(unittest.TestCase):
    def setUp(self):
        self.base = graph((make_node("p", "abcdef"),))
        old = self.base.node("p")
        self.new_tokens = tuple(f"new-{i}" for i in range(6))
        self.current = ParagraphGraph(
            1,
            (
                ParagraphNode(
                    "p2",
                    "abcdef",
                    Classification.INTERNAL,
                    self.new_tokens,
                ),
            ),
        )
        self.record = ReplaceRecord(
            revision=1,
            reason="同字替换",
            node_pairs=(("p", "p2"),),
            token_pairs=tuple(zip(old.origins, self.new_tokens)),
            span_pairs={"p": ((Span(0, 6), Span(0, 6)),)},
        )

    def test_same_text_new_identity_keeps_lineage(self):
        fragment = PublicFragment("f", (FragmentPart("p", Span(1, 4)),))
        current_fragment = PublicFragment(
            "f", (FragmentPart("p2", Span(1, 4)),)
        )
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, self.current,
            (self.record,), current_fragment,
            Classification.SECRET.value, {1: self.base},
        )
        self.assertTrue(result.ok, msg=result.failure)
        self.assertEqual(
            result.parts, (FragmentPart("p2", Span(1, 4)),)
        )
        self.assertEqual(result.origin_tokens, tuple(self.new_tokens[1:4]))

    def test_broken_token_pair_suspends_with_origin_lost(self):
        old = self.base.node("p")
        # 只提供部分令牌对，制造链路断裂
        broken = ReplaceRecord(
            revision=1,
            reason="残缺替换",
            node_pairs=(("p", "p2"),),
            token_pairs=tuple(
                (old.origins[i], self.new_tokens[i]) for i in (0, 1, 2)
            ),
            span_pairs={"p": ((Span(0, 6), Span(0, 6)),)},
        )
        fragment = PublicFragment("f", (FragmentPart("p", Span(1, 4)),))
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, self.current,
            (broken,), None,
            Classification.SECRET.value, {1: self.base},
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.failure.code, FailureCode.ORIGIN_LOST)

    def test_chained_replace_closure(self):
        # 第二次同字替换：p2 -> p3
        newest = tuple(f"new2-{i}" for i in range(6))
        graph2 = ParagraphGraph(
            2,
            (
                ParagraphNode(
                    "p3", "abcdef", Classification.INTERNAL, newest
                ),
            ),
        )
        second = ReplaceRecord(
            revision=2,
            reason="再次同字替换",
            node_pairs=(("p2", "p3"),),
            token_pairs=tuple(zip(self.new_tokens, newest)),
            span_pairs={"p2": ((Span(0, 6), Span(0, 6)),)},
        )
        fragment = PublicFragment("f", (FragmentPart("p", Span(2, 5)),))
        current_fragment = PublicFragment(
            "f", (FragmentPart("p3", Span(2, 5)),)
        )
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, graph2,
            (self.record, second), current_fragment,
            Classification.SECRET.value,
            {1: self.base, 2: self.current},
        )
        self.assertTrue(result.ok, msg=result.failure)
        self.assertEqual(result.origin_tokens, tuple(newest[2:5]))


class GateFailureTest(unittest.TestCase):
    def setUp(self):
        self.base = graph((make_node("p", "abcdef", Classification.INTERNAL),))

    def test_classification_breach(self):
        # 密级上调到 SECRET，审核方天花板仅 INTERNAL
        current = ParagraphGraph(
            1,
            (
                ParagraphNode(
                    "p",
                    "abcdef",
                    Classification.SECRET,
                    self.base.node("p").origins,
                ),
            ),
        )
        upgrade = UpgradeRecord(
            1, "上调", "p", "internal", "secret"
        )
        fragment = PublicFragment("f", (FragmentPart("p", Span(0, 3)),))
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, current,
            (upgrade,), fragment,
            Classification.INTERNAL.value, {1: self.base},
        )
        self.assertFalse(result.ok)
        self.assertEqual(
            result.failure.code, FailureCode.CLASSIFICATION_BREACH
        )

    def test_fragment_retracted(self):
        current = self.base
        fragment = PublicFragment("f", (FragmentPart("p", Span(0, 3)),))
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, current,
            (), None,  # 片段已整体收回
            Classification.SECRET.value,
        )
        self.assertFalse(result.ok)
        self.assertEqual(
            result.failure.code, FailureCode.FRAGMENT_RETRACTED
        )

    def test_origin_mismatch_detected(self):
        # 当前图文本/长度相同但令牌被换成无链路令牌 -> 不同源
        rogue = tuple(f"rogue-{i}" for i in range(6))
        current = ParagraphGraph(
            1,
            (
                ParagraphNode(
                    "p", "abcdef", Classification.INTERNAL, rogue
                ),
            ),
        )
        fragment = PublicFragment("f", (FragmentPart("p", Span(0, 3)),))
        result = relocate_anchor(
            "anc-x", "f", fragment.parts, self.base, current,
            (), fragment,
            Classification.SECRET.value,
        )
        self.assertFalse(result.ok)
        self.assertEqual(
            result.failure.code, FailureCode.ORIGIN_MISMATCH
        )

    def test_node_gone(self):
        # 当前图里节点被换成另一个编号且无任何记录解释
        current = ParagraphGraph(
            1,
            (
                ParagraphNode(
                    "ghost",
                    "abcdef",
                    Classification.INTERNAL,
                    self.base.node("p").origins,
                ),
            ),
        )
        fragment = PublicFragment(
            "f", (FragmentPart("ghost", Span(0, 3)),)
        )
        result = relocate_anchor(
            "anc-x", "f",
            (FragmentPart("p", Span(0, 3)),),
            self.base, current, (), fragment,
            Classification.SECRET.value,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.failure.code, FailureCode.NODE_GONE)


if __name__ == "__main__":
    unittest.main()
