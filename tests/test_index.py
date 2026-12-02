"""索引重建与查询测试：位置、长度、词典、短语与邻近匹配。"""

import json
import unittest

from public_index import (
    Document,
    Fragment,
    Hidden,
    Match,
    Ref,
    build_public_index,
)


class IndexRebuildTest(unittest.TestCase):
    def setUp(self):
        self.fragments = {
            "f": Fragment("f", ["shared", Hidden(["h"]), "tail"]),
        }
        self.docs = [
            Document(
                "d1",
                ["alpha", "beta", Ref("f"), "alpha", Hidden(["z"]), "end"],
            ),
            Document("d2", ["beta", "gamma"]),
        ]
        self.index = build_public_index(self.docs, self.fragments)

    def test_vocabulary_rebuilt_from_public_view_only(self):
        self.assertEqual(
            self.index.vocabulary,
            ("alpha", "beta", "end", "gamma", "shared", "tail"),
        )
        # 保密段用词绝不进入词典。
        self.assertNotIn("h", self.index.vocabulary)
        self.assertNotIn("z", self.index.vocabulary)

    def test_document_length_is_visible_length(self):
        # d1 可见词元: alpha beta shared tail alpha end -> 6
        self.assertEqual(self.index.document_length("d1"), 6)
        self.assertEqual(self.index.document_length("d2"), 2)

    def test_repeated_term_returns_every_position(self):
        positions = self.index.positions("alpha")["d1"]
        self.assertEqual([p.offset for p in positions], [0, 4])
        self.assertEqual([p.segment for p in positions], [0, 1])

    def test_positions_include_segment_id_for_each_occurrence(self):
        positions = self.index.positions("beta")
        self.assertEqual(positions["d1"][0].offset, 1)
        self.assertEqual(positions["d2"][0].offset, 0)

    def test_postings_absent_for_unknown_term(self):
        self.assertEqual(dict(self.index.positions("nope")), {})


class PhraseQueryTest(unittest.TestCase):
    def test_phrase_matches_inside_segment(self):
        index = build_public_index(
            [Document("d", ["a", "b", "c", "a", "b"])], {}
        )
        self.assertEqual(
            index.phrase_query(["a", "b"]),
            (
                Match(doc_id="d", start=0, end=1, segment=0),
                Match(doc_id="d", start=3, end=4, segment=0),
            ),
        )

    def test_phrase_cannot_cross_barrier(self):
        index = build_public_index(
            [Document("d", ["a", Hidden(["x", "y"]), "b"])], {}
        )
        self.assertEqual(index.phrase_query(["a", "b"]), ())
        # 单侧短语仍可命中。
        self.assertEqual(
            index.phrase_query(["b"]),
            (Match(doc_id="d", start=1, end=1, segment=1),),
        )

    def test_phrase_blocked_by_coalesced_barriers(self):
        index = build_public_index(
            [Document("d", ["a", Hidden(["1"]), Hidden(["2"]), "b"])], {}
        )
        self.assertEqual(index.phrase_query(["a", "b"]), ())

    def test_phrase_inside_reused_fragment(self):
        fragments = {"f": Fragment("f", ["x", "y"])}
        index = build_public_index(
            [Document("d", [Ref("f"), "m", Ref("f")])], fragments
        )
        matches = index.phrase_query(["x", "y"])
        self.assertEqual([(m.start, m.end, m.segment) for m in matches], [(0, 1, 0), (3, 4, 0)])

    def test_phrase_with_repeated_terms(self):
        index = build_public_index(
            [Document("d", ["x", "x", "x", "y"])], {}
        )
        matches = index.phrase_query(["x", "x"])
        self.assertEqual([(m.start, m.end) for m in matches], [(0, 1), (1, 2)])

    def test_single_term_query_returns_all_occurrences(self):
        index = build_public_index(
            [Document("d", ["w", Hidden(["s"]), "w", "w"])], {}
        )
        matches = index.phrase_query(["w"])
        self.assertEqual([m.start for m in matches], [0, 1, 2])
        self.assertEqual([m.segment for m in matches], [0, 1, 1])

    def test_empty_query_returns_nothing(self):
        index = build_public_index([Document("d", ["a"])], {})
        self.assertEqual(index.phrase_query([]), ())

    def test_invalid_query_inputs(self):
        index = build_public_index([Document("d", ["a"])], {})
        with self.assertRaises(TypeError):
            index.phrase_query("a")
        with self.assertRaises(ValueError):
            index.phrase_query(["a", ""])


class ProximityQueryTest(unittest.TestCase):
    def test_slop_zero_equals_phrase(self):
        index = build_public_index(
            [Document("d", ["a", "b", "c"])], {}
        )
        self.assertEqual(
            index.proximity_query(["a", "c"], max_gap=0),
            (),
        )

    def test_slop_counts_only_within_visible_segment(self):
        index = build_public_index(
            [Document("d", ["a", "x", "y", "b", "z", "b"])], {}
        )
        # a ... b 间隔 2 个词元（x, y）。
        self.assertEqual(
            [(m.start, m.end) for m in index.proximity_query(["a", "b"], 2)],
            [(0, 3)],
        )
        self.assertEqual(index.proximity_query(["a", "b"], 1), ())
        # 两个 b 间隔 1 个词元（z）。
        self.assertEqual(
            [(m.start, m.end) for m in index.proximity_query(["b", "b"], 1)],
            [(3, 5)],
        )

    def test_proximity_never_crosses_barrier(self):
        index = build_public_index(
            [Document("d", ["a", "x", Hidden(["s"]), "y", "b"])], {}
        )
        # 即使给出很大的词距，分隔符两侧也不能命中。
        self.assertEqual(index.proximity_query(["a", "b"], 100), ())
        self.assertEqual(index.proximity_query(["a", "y"], 100), ())
        # 段内邻近仍正常。
        self.assertEqual(
            [(m.start, m.end) for m in index.proximity_query(["y", "b"], 0)],
            [(2, 3)],
        )

    def test_three_term_proximity_chain(self):
        index = build_public_index(
            [Document("d", ["a", "m1", "b", "m2", "c"])], {}
        )
        self.assertEqual(
            [(m.start, m.end) for m in index.proximity_query(["a", "b", "c"], 1)],
            [(0, 4)],
        )
        self.assertEqual(index.proximity_query(["a", "b", "c"], 0), ())

    def test_negative_slop_rejected(self):
        index = build_public_index([Document("d", ["a"])], {})
        with self.assertRaises(ValueError):
            index.proximity_query(["a"], -1)

    def test_query_missing_term_returns_nothing(self):
        index = build_public_index([Document("d", ["a", "b"])], {})
        self.assertEqual(index.phrase_query(["a", "zzz"]), ())

    def test_repeated_anchor_terms_terminate_and_match_each_chain(self):
        # 回归测试：首词大量重复且后继词落在段外时，查询必须终止，
        # 且每个可行锚点都能独立成链（覆盖游标推进的边界情况）。
        tokens = ["a", "a", "a", "b", "a", Hidden(["x"]), "b", "a", "b"]
        index = build_public_index([Document("d", tokens)], {})
        matches = index.proximity_query(["a", "b"], 0)
        # 段 0: a a a b a，只有 offset 2 的 a 与 offset 3 的 b 严格相邻；
        # 段 1: b a b，相邻 (a,b) 的起点为公开 offset 6。
        self.assertEqual(
            [(m.start, m.end, m.segment) for m in matches],
            [(2, 3, 0), (6, 7, 1)],
        )
        # slop 放大后，段 0 中 offset 0/1/2 的三个 a 都能在词距内连到
        # b(offset 3)；offset 3/4 的 a 之后同段再无 b。跨段一律不命中。
        wide = index.proximity_query(["a", "b"], 50)
        self.assertEqual(
            [(m.start, m.segment) for m in wide],
            [(0, 0), (1, 0), (2, 0), (6, 1)],
        )


class MultiDocumentQueryTest(unittest.TestCase):
    def test_matches_grouped_and_sorted_per_document(self):
        index = build_public_index(
            [
                Document("z", ["k", "v", Hidden(["s"]), "k", "v"]),
                Document("a", ["k", "v"]),
            ],
            {},
        )
        matches = index.phrase_query(["k", "v"])
        self.assertEqual(
            [(m.doc_id, m.start, m.segment) for m in matches],
            [("a", 0, 0), ("z", 0, 0), ("z", 2, 1)],
        )
        self.assertEqual(index.doc_ids, ("a", "z"))

    def test_duplicate_doc_id_rejected(self):
        with self.assertRaises(ValueError):
            build_public_index(
                [Document("d", ["a"]), Document("d", ["b"])], {}
            )


class PackageTest(unittest.TestCase):
    def test_package_is_json_serializable_and_complete(self):
        index = build_public_index(
            [Document("d", ["a", "b", Hidden(["secret-token"]), "a"])], {}
        )
        package = index.to_package()
        # 纯基础类型，可直接 JSON 序列化。
        encoded = json.dumps(package, ensure_ascii=False, sort_keys=True)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["documents"]["d"]["length"], 3)
        self.assertEqual(
            decoded["documents"]["d"]["segments"], [["a", "b"], ["a"]]
        )
        self.assertEqual(decoded["documents"]["d"]["segment_offsets"], [0, 2])
        self.assertEqual(decoded["vocabulary"], ["a", "b"])
        self.assertEqual(
            decoded["postings"]["a"]["d"],
            [
                {"offset": 0, "segment": 0},
                {"offset": 2, "segment": 1},
            ],
        )
        # 保密段的完整词元绝不进入外发包。
        self.assertNotIn("secret-token", encoded)

    def test_json_output_is_deterministic(self):
        index = build_public_index(
            [Document("d", ["b", Hidden(["x"]), "a", "b"])], {}
        )
        self.assertEqual(index.to_json(), index.to_json())


if __name__ == "__main__":
    unittest.main()
