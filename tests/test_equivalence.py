"""题面核心场景：两版仅改动隐藏段的原稿，索引必须完全一致。"""

import unittest

from public_index import (
    CyclicReferenceError,
    Document,
    Fragment,
    Hidden,
    Ref,
    build_public_index,
)


class VersionEquivalenceTest(unittest.TestCase):
    def _build(self, docs, fragments):
        return build_public_index(docs, fragments)

    def test_hidden_length_and_wording_changes_yield_identical_index(self):
        # 版本一：隐藏段短、用词为 secret*。
        v1_fragments = {
            "boilerplate": Fragment(
                "boilerplate",
                ["terms", Hidden(["secret-a"]), "conditions"],
            ),
        }
        v1_docs = [
            Document(
                "policy",
                [
                    "open",
                    Ref("boilerplate"),
                    Hidden(["secret-b"]),
                    "closing",
                    "open",
                ],
            )
        ]

        # 版本二：公开词元、片段结构与可见顺序完全相同，只改隐藏段
        # 的长度与用词（包括片段内部与文档主体中的隐藏段）。
        v2_fragments = {
            "boilerplate": Fragment(
                "boilerplate",
                [
                    "terms",
                    Hidden(["redacted", "redacted", "redacted", "redacted"]),
                    "conditions",
                ],
            ),
        }
        v2_docs = [
            Document(
                "policy",
                [
                    "open",
                    Ref("boilerplate"),
                    Hidden(["classified", "need-to-know", "omitted"]),
                    "closing",
                    "open",
                ],
            )
        ]

        index_v1 = self._build(v1_docs, v1_fragments)
        index_v2 = self._build(v2_docs, v2_fragments)

        self.assertEqual(index_v1.to_package(), index_v2.to_package())
        self.assertEqual(index_v1.to_json(), index_v2.to_json())
        self.assertEqual(index_v1, index_v2)

    def test_repeated_public_term_still_returns_every_correct_position(self):
        fragments = {
            "note": Fragment("note", ["open", Hidden(["h1", "h2"]), "open"]),
        }
        docs = [
            Document(
                "d",
                ["open", Ref("note"), Hidden(["h3"]), "open", "other"],
            )
        ]
        index = self._build(docs, fragments)

        # "open" 在公开视图中出现 4 次，位置必须逐一可查且带正确段号。
        # 段结构: (open, open) | (open) | (open, other)
        positions = index.positions("open")["d"]
        self.assertEqual(
            [(p.offset, p.segment) for p in positions],
            [(0, 0), (1, 0), (2, 1), (3, 2)],
        )
        # 文档长度只数可见词元：open open open open other -> 5。
        self.assertEqual(index.document_length("d"), 5)

        # 每个位置都能被单术语查询命中。
        matches = index.phrase_query(["open"])
        self.assertEqual(
            [(m.start, m.segment) for m in matches],
            [(0, 0), (1, 0), (2, 1), (3, 2)],
        )

    def test_visible_change_breaks_equivalence(self):
        # 反证：改动公开词元时索引必须能体现差异。
        index_a = build_public_index(
            [Document("d", ["a", Hidden(["x"]), "b"])], {}
        )
        index_b = build_public_index(
            [Document("d", ["a", Hidden(["y", "z"]), "c"])], {}
        )
        self.assertNotEqual(index_a, index_b)

    def test_different_barrier_layout_but_same_visible_tokens_differs(self):
        # 可见词元相同但分隔符位置不同，外发包仍应不同，
        # 因为段边界决定短语能否命中，属于公开视图信息。
        one_barrier = build_public_index(
            [Document("d", ["a", Hidden(["x"]), "b", "c"])], {}
        )
        two_barriers = build_public_index(
            [Document("d", ["a", "b", Hidden(["x"]), "c"])], {}
        )
        self.assertNotEqual(one_barrier, two_barriers)

    def test_equivalence_holds_across_multi_document_package(self):
        fragments_v1 = {
            "f": Fragment("f", ["pub", Hidden(["s"]), "pub"]),
        }
        fragments_v2 = {
            "f": Fragment(
                "f", ["pub", Hidden(["s", "s", "s", "s", "s"]), "pub"]
            ),
        }
        docs = [
            Document("d1", [Ref("f"), "tail"]),
            Document("d2", ["head", Hidden(["x"]), Ref("f")]),
        ]
        i1 = build_public_index(docs, fragments_v1)
        i2 = build_public_index(docs, fragments_v2)
        self.assertEqual(i1.to_json(), i2.to_json())


class CyclicDocumentIsRejectedTest(unittest.TestCase):
    def test_build_fails_for_cyclic_document_and_reports_it(self):
        fragments = {
            "a": Fragment("a", [Ref("b")]),
            "b": Fragment("b", [Ref("a")]),
        }
        docs = [
            Document("good", ["fine"]),
            Document("bad", [Ref("a")]),
        ]
        with self.assertRaises(CyclicReferenceError):
            build_public_index(docs, fragments)

    def test_non_cyclic_documents_after_cyclic_one_still_buildable_alone(self):
        fragments = {
            "loop": Fragment("loop", [Ref("loop")]),
        }
        with self.assertRaises(CyclicReferenceError):
            build_public_index([Document("bad", [Ref("loop")])], fragments)
        # 环是数据本身的问题；不含环的文档不受影响，可独立构建。
        clean = build_public_index([Document("good", ["ok"])], fragments)
        self.assertEqual(clean.vocabulary, ("ok",))


if __name__ == "__main__":
    unittest.main()
