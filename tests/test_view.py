"""公开视图展开的测试：片段复用、分隔符合并、环检测与边界情况。"""

import unittest

from public_index import (
    CyclicReferenceError,
    Document,
    Fragment,
    Hidden,
    InvalidDocumentError,
    Position,
    Ref,
    UnknownFragmentError,
    expand_public_view,
)


def view_of(elements, fragments=None):
    return expand_public_view(Document("d", elements), fragments or {})


class ExpandBasicTest(unittest.TestCase):
    def test_plain_tokens_become_single_segment(self):
        view = view_of(["a", "b", "c"])
        self.assertEqual(view.segments, (("a", "b", "c"),))
        self.assertEqual(view.tokens, ("a", "b", "c"))
        self.assertEqual(view.visible_length, 3)
        self.assertEqual(view.segment_offsets(), (0,))

    def test_positions_are_offsets_with_segment_ids(self):
        view = view_of(["a", Hidden(["x"]), "b", "c"])
        self.assertEqual(view.segments, (("a",), ("b", "c")))
        self.assertEqual(
            view.positions(),
            (
                Position(offset=0, segment=0),
                Position(offset=1, segment=1),
                Position(offset=2, segment=1),
            ),
        )
        # 分隔符不占位：可见偏移连续编号。
        self.assertEqual(view.segment_offsets(), (0, 1))

    def test_empty_document(self):
        view = view_of([])
        self.assertEqual(view.segments, ())
        self.assertEqual(view.tokens, ())
        self.assertEqual(view.visible_length, 0)
        self.assertEqual(view.positions(), ())
        self.assertEqual(view.segment_offsets(), ())


class BarrierCoalescingTest(unittest.TestCase):
    def test_adjacent_hidden_blocks_merge_into_one_barrier(self):
        view = view_of(["a", Hidden(["x"]), Hidden(["y", "z"]), "b"])
        self.assertEqual(view.segments, (("a",), ("b",)))
        self.assertEqual(view.visible_length, 2)

    def test_leading_and_trailing_hidden_produce_no_empty_segments(self):
        self.assertEqual(view_of([Hidden(["x"]), "a"]).segments, (("a",),))
        self.assertEqual(view_of(["a", Hidden(["x"])]).segments, (("a",),))
        self.assertEqual(view_of([Hidden(["x"])]).segments, ())
        self.assertEqual(
            view_of([Hidden(["x"]), Hidden(["y"]), "a", Hidden(["z"])]).segments,
            (("a",),),
        )

    def test_hidden_inside_referenced_fragment_is_one_barrier(self):
        fragments = {
            "f": Fragment(
                "f",
                ["p", Hidden(["s1", "s2"]), Hidden(["s3"]), "q"],
            )
        }
        view = view_of(["a", Ref("f"), "b"], fragments)
        # 片段内连续保密段只切一次。
        self.assertEqual(view.segments, (("a", "p"), ("q", "b")))

    def test_barriers_separated_by_visible_token_are_distinct(self):
        view = view_of(["a", Hidden(["x"]), "m", Hidden(["y"]), "b"])
        self.assertEqual(view.segments, (("a",), ("m",), ("b",)))


class FragmentExpansionTest(unittest.TestCase):
    def test_fragment_inlined(self):
        fragments = {"f": Fragment("f", ["x", "y"])}
        view = view_of(["a", Ref("f"), "b"], fragments)
        self.assertEqual(view.segments, (("a", "x", "y", "b"),))

    def test_fragment_reused_multiple_times(self):
        fragments = {"f": Fragment("f", ["x"])}
        view = view_of([Ref("f"), "m", Ref("f")], fragments)
        self.assertEqual(view.tokens, ("x", "m", "x"))
        offsets = [p.offset for p in view.positions()]
        self.assertEqual(offsets, [0, 1, 2])

    def test_diamond_reference_is_not_a_cycle(self):
        fragments = {
            "a": Fragment("a", [Ref("b"), Ref("b")]),
            "b": Fragment("b", ["x"]),
        }
        view = view_of([Ref("a")], fragments)
        self.assertEqual(view.tokens, ("x", "x"))

    def test_nested_fragments(self):
        fragments = {
            "outer": Fragment("outer", ["o1", Ref("inner"), "o2"]),
            "inner": Fragment("inner", ["i1", "i2"]),
        }
        view = view_of(["s", Ref("outer"), "e"], fragments)
        self.assertEqual(view.tokens, ("s", "o1", "i1", "i2", "o2", "e"))

    def test_unknown_fragment_raises(self):
        with self.assertRaises(UnknownFragmentError):
            view_of([Ref("missing")])

    def test_direct_self_cycle_raises(self):
        fragments = {"f": Fragment("f", [Ref("f")])}
        with self.assertRaises(CyclicReferenceError):
            view_of([Ref("f")], fragments)

    def test_indirect_cycle_raises_and_names_chain(self):
        fragments = {
            "a": Fragment("a", [Ref("b")]),
            "b": Fragment("b", [Ref("c")]),
            "c": Fragment("c", [Ref("a")]),
        }
        with self.assertRaises(CyclicReferenceError) as ctx:
            view_of([Ref("a")], fragments)
        self.assertIn("a", str(ctx.exception))
        self.assertIn("c", str(ctx.exception))

    def test_cycle_inside_hidden_block_still_raises(self):
        # 保密段不透明，但其中的结构性环仍必须单独报错。
        fragments = {
            "f": Fragment("f", [Hidden(["cover"]), Ref("g")]),
            "g": Fragment("g", [Ref("f")]),
        }
        with self.assertRaises(CyclicReferenceError):
            view_of([Ref("f")], fragments)

    def test_reusing_fragment_after_a_cycle_path_is_fine(self):
        # 同一片段在不同展开分支重复使用（菱形）不残留展开栈状态。
        fragments = {
            "a": Fragment("a", [Ref("shared"), Ref("shared")]),
            "shared": Fragment("shared", ["z"]),
        }
        view = view_of([Ref("a"), Ref("shared")], fragments)
        self.assertEqual(view.tokens, ("z", "z", "z"))


class HiddenLeakageTest(unittest.TestCase):
    def test_hidden_tokens_never_appear_in_view(self):
        view = view_of(
            ["keep", Hidden(["secret1", "secret2"]), "visible", Hidden(["secret3"])]
        )
        joined = " ".join(view.tokens)
        for leaked in ("secret1", "secret2", "secret3"):
            self.assertNotIn(leaked, joined)
        self.assertEqual(view.tokens, ("keep", "visible"))

    def test_hidden_length_does_not_change_offsets(self):
        short = view_of(["a", Hidden(["x"]), "b"])
        long = view_of(["a", Hidden(["x"] * 50), "b"])
        self.assertEqual(short.segments, long.segments)
        self.assertEqual(short.positions(), long.positions())
        self.assertEqual(short.visible_length, long.visible_length)


class ValidationTest(unittest.TestCase):
    def test_empty_token_rejected(self):
        with self.assertRaises(InvalidDocumentError):
            Document("d", [""])
        with self.assertRaises(InvalidDocumentError):
            Hidden(["ok", ""])

    def test_string_instead_of_sequence_rejected(self):
        with self.assertRaises(InvalidDocumentError):
            Document("d", "abc")
        with self.assertRaises(InvalidDocumentError):
            Fragment("f", "abc")

    def test_bad_element_type_rejected(self):
        with self.assertRaises(InvalidDocumentError):
            Document("d", [1])

    def test_empty_ids_rejected(self):
        with self.assertRaises(InvalidDocumentError):
            Document("", ["a"])
        with self.assertRaises(InvalidDocumentError):
            Fragment("", ["a"])
        with self.assertRaises(InvalidDocumentError):
            Ref("")


if __name__ == "__main__":
    unittest.main()
