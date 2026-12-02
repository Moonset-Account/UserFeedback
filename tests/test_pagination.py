"""排序键 (距离, 规范化键, 行号) 与分页可达性测试。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictionary_index import DictionaryIndex  # noqa: E402


class SortOrderTests(unittest.TestCase):
    def test_order_by_distance_then_key_then_row_id(self):
        # 查询 "a" cap=1：
        #   行 99 "a"        -> key "a"   距离 0
        #   行 100 "ba"      -> key "ba"  距离 1（换位/插入）
        #   行 101 "aa"      -> key "aa"  距离 1（插入）
        #   行 102 "ab"      -> key "ab"  距离 1（插入）
        #   行 103 "ca"      -> key "ca"  距离 1（插入）
        # 同距离内按规范化键码点序，同键再按行号。
        idx = DictionaryIndex(
            [
                (100, "ba"),
                (101, "aa"),
                (102, "ab"),
                (103, "ca"),
                (99, "a"),
            ]
        )
        page = idx.search("a", 1)
        self.assertEqual(
            [(m.distance, m.key, m.row_id) for m in page.matches],
            [
                (0, "a", 99),
                (1, "aa", 101),
                (1, "ab", 102),
                (1, "ba", 100),
                (1, "ca", 103),
            ],
        )

    def test_same_normalized_key_variants_share_distance_and_order_by_id(self):
        # "ca" / "CA" / "Ca" 规范化后都是 "ca"，同键的每一行都必须出现，
        # 且同键按行号排序。
        idx = DictionaryIndex(
            [(300, "CA"), (100, "ca"), (200, "Ca"), (400, "cA")]
        )
        result = idx.search("cA", 0)  # 查询本身规范化为 ca
        self.assertEqual(result.row_ids, [100, 200, 300, 400])
        self.assertTrue(all(m.distance == 0 for m in result.matches))
        self.assertTrue(all(m.key == "ca" for m in result.matches))


class OffsetLimitTests(unittest.TestCase):
    def setUp(self) -> None:
        # 8 行全部规范化为同一键 "x"（原词大小写变体），cap=0 全命中。
        self.rows = [(100 + i, w) for i, w in enumerate(["x", "X", "x", "XX"][:2] * 4)]
        self.idx = DictionaryIndex(self.rows)

    def test_limit_and_offset_slices_global_order(self):
        ordered = [rid for rid, _ in sorted(self.rows)]
        full = self.idx.search("x", 0)
        self.assertEqual(full.row_ids, ordered)
        self.assertEqual(full.total, 8)

        p0 = self.idx.search("x", 0, limit=3, offset=0)
        self.assertEqual(p0.row_ids, ordered[:3])
        self.assertEqual(p0.offset, 0)
        self.assertEqual(p0.limit, 3)
        self.assertTrue(p0.has_more)

        p1 = self.idx.search("x", 0, limit=3, offset=3)
        self.assertEqual(p1.row_ids, ordered[3:6])
        self.assertTrue(p1.has_more)

        p2 = self.idx.search("x", 0, limit=3, offset=6)
        self.assertEqual(p2.row_ids, ordered[6:8])
        self.assertFalse(p2.has_more)

        # 偏移越过末尾返回空页，total 不变。
        p3 = self.idx.search("x", 0, limit=3, offset=99)
        self.assertEqual(p3.row_ids, [])
        self.assertFalse(p3.has_more)
        self.assertEqual(p3.total, 8)

    def test_every_same_key_row_reachable_by_paging(self):
        # 页大小 2，逐页翻完同键的 8 行，不重不漏。
        cursor = self.idx.open_cursor("x", 0, page_size=2)
        seen: list[int] = []
        pages = 0
        for page in cursor.iter_pages():
            pages += 1
            seen.extend(page.row_ids)
        self.assertEqual(pages, 4)
        self.assertEqual(sorted(seen), sorted(rid for rid, _ in self.rows))
        self.assertEqual(len(seen), 8)
        self.assertTrue(cursor.exhausted)

    def test_invalid_paging_arguments(self):
        with self.assertRaises(ValueError):
            self.idx.search("x", 0, limit=0)
        with self.assertRaises(ValueError):
            self.idx.search("x", 0, limit=-1)
        with self.assertRaises(ValueError):
            self.idx.search("x", 0, offset=-1)
        with self.assertRaises(ValueError):
            self.idx.open_cursor("x", 0, page_size=0)


class CursorMetadataTests(unittest.TestCase):
    def test_cursor_carries_expanded_prefix_count(self):
        idx = DictionaryIndex([(10, "CA"), (20, "ac"), (30, "AC"), (40, "abc"), (50, "cab")])
        via_search = idx.search("ca", 1)
        cursor = idx.open_cursor("ca", 1, page_size=2)
        self.assertEqual(cursor.expanded_prefixes, via_search.expanded_prefixes)
        self.assertEqual(cursor.total_prefixes, via_search.total_prefixes)
        self.assertEqual(cursor.snapshot_version, via_search.snapshot_version)
        page = cursor.next_page()
        self.assertEqual(page.expanded_prefixes, via_search.expanded_prefixes)
        self.assertEqual(page.normalized_query, "ca")
        self.assertEqual(page.max_distance, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
