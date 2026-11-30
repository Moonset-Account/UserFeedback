import unittest

try:  # `discover -s tests` 顶层导入 + python -I 场景的路径自举
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # type: ignore[no-redef]  # noqa: F401

from doc_boundary.errors import ValidationError
from doc_boundary.models import (
    AnchorCodec,
    AnnotationItem,
    Classification,
    CitableScope,
    FragmentPart,
    ParagraphGraph,
    ParagraphNode,
    PublicFragment,
    Span,
    build_fragment,
)

try:
    from .synth import make_node
except ImportError:  # `python3 -m unittest discover -s tests` 顶层导入模式
    from synth import make_node


class SpanModelTest(unittest.TestCase):
    def test_valid_and_length(self):
        span = Span(2, 5)
        self.assertEqual(len(span), 3)
        self.assertFalse(span.is_empty())
        self.assertTrue(Span(0, 0).is_empty())

    def test_rejects_negative_and_reversed(self):
        with self.assertRaises(ValidationError):
            Span(-1, 2)
        with self.assertRaises(ValidationError):
            Span(3, 2)

    def test_rejects_bool(self):
        with self.assertRaises(ValidationError):
            Span(True, 2)  # type: ignore[arg-type]


class ParagraphNodeTest(unittest.TestCase):
    def test_origins_must_match_text_length(self):
        with self.assertRaises(ValidationError):
            ParagraphNode("n", "abc", Classification.PUBLIC, ("a", "b"))

    def test_classification_string_normalized(self):
        node = ParagraphNode("n", "ab", "public", ("a", "b"))
        self.assertIs(node.classification, Classification.PUBLIC)

    def test_slice_helpers(self):
        node = make_node("n", "hello world", Classification.PUBLIC)
        self.assertEqual(node.slice_text(Span(0, 5)), "hello")
        self.assertEqual(node.slice_origins(Span(6, 11)), tuple(
            f"n-o{i}" for i in range(6, 11)
        ))


class GraphAndFragmentTest(unittest.TestCase):
    def test_duplicate_node_rejected(self):
        nodes = (
            make_node("n", "ab"),
            make_node("n", "cd"),
        )
        with self.assertRaises(ValidationError):
            ParagraphGraph(0, nodes)

    def test_lookup_and_index(self):
        graph = ParagraphGraph(0, (make_node("a", "x"), make_node("b", "y")))
        self.assertEqual(graph.index_of("b"), 1)
        self.assertTrue(graph.has_node("a"))
        with self.assertRaises(ValidationError):
            graph.node("missing")

    def test_fragment_validation_and_builder(self):
        fragment = build_fragment("f", [("a", 0, 1)])
        self.assertEqual(
            fragment,
            PublicFragment("f", (FragmentPart("a", Span(0, 1)),)),
        )
        with self.assertRaises(ValidationError):
            PublicFragment("f", ())
        with self.assertRaises(ValidationError):
            PublicFragment("f", (FragmentPart("a", Span(1, 1)),))


class CitableScopeTest(unittest.TestCase):
    def test_allows(self):
        citable = CitableScope(
            frozenset({"f1"}), Classification.CONFIDENTIAL
        )
        self.assertTrue(citable.allows("f1"))
        self.assertFalse(citable.allows("f2"))

    def test_classification_ordering(self):
        self.assertLess(
            Classification.PUBLIC, Classification.CONFIDENTIAL
        )
        self.assertGreaterEqual(
            Classification.SECRET, Classification.SECRET
        )


class AnchorCodecTest(unittest.TestCase):
    def test_stable_within_disclosure_opaque_and_unique_across(self):
        span = Span(2, 5)
        codec_a = AnchorCodec("disc-a", b"secret-a")
        codec_b = AnchorCodec("disc-b", b"secret-b")
        anchor_a1 = codec_a.encode("f1", "p1", span)
        anchor_a2 = codec_a.encode("f1", "p1", span)
        anchor_b = codec_b.encode("f1", "p1", span)
        # 同披露同位置：确定性稳定
        self.assertEqual(anchor_a1, anchor_a2)
        # 不同披露：锚点不同，无法跨审核方对齐
        self.assertNotEqual(anchor_a1, anchor_b)
        # 不透明：不含内部节点编号与区间
        self.assertNotIn("p1", anchor_a1)
        self.assertNotIn("disc-a", anchor_a1)
        self.assertTrue(anchor_a1.startswith("anc-"))

    def test_decode_only_through_own_index(self):
        codec = AnchorCodec("disc-a", b"secret-a")
        anchor = codec.encode("f1", "p1", Span(0, 2))
        index = {anchor: ("f1", "p1", Span(0, 2))}
        self.assertEqual(
            codec.decode_known(anchor, index), ("f1", "p1", Span(0, 2))
        )
        from doc_boundary.errors import UnknownAnchorError

        with self.assertRaises(UnknownAnchorError):
            codec.decode_known("anc-deadbeef", index)


class AnnotationItemTest(unittest.TestCase):
    def test_non_empty(self):
        AnnotationItem(("anc-1",), "comment")
        with self.assertRaises(ValidationError):
            AnnotationItem((), "comment")
        with self.assertRaises(ValidationError):
            AnnotationItem(("anc-1",), "   ")

    def test_duplicate_anchor_in_item_rejected(self):
        with self.assertRaises(ValidationError):
            AnnotationItem(("anc-1", "anc-1"), "comment")


if __name__ == "__main__":
    unittest.main()
