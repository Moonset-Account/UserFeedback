"""题面给出的固定场景端到端验收测试。

建表：行 10=CA、20=ac、30=AC、40=abc、50=cab。
查询 "ca"，上限 1，每页 2 行：首页必须是 10、20。
随后事务内删除 30、插入行 15=CA 并整体提交；
提交前打开的分页游标继续读到旧版本的 30、50；
新查询顺序为 10、15、20、50。
上限放宽到 2 时，行 40（abc，距离 3）仍被排除。
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictionary_index import DictionaryIndex, edit_distance  # noqa: E402

SEED_ROWS = [(10, "CA"), (20, "ac"), (30, "AC"), (40, "abc"), (50, "cab")]


class PromptScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.index = DictionaryIndex(SEED_ROWS)

    def test_normalized_keys_match_prompt(self):
        self.assertEqual(
            {rid: row.key for rid, row in ((r.row_id, r) for r in self.index.rows())},
            {10: "ca", 20: "ac", 30: "ac", 40: "abc", 50: "cab"},
        )

    def test_critical_distance_row40(self):
        # 题面换位规则下 ca -> abc 的距离是 3，而非 2。
        self.assertEqual(edit_distance("ca", "abc"), 3)

    def test_first_page_is_10_20_at_cap1(self):
        page = self.index.search("ca", 1, limit=2, offset=0)
        self.assertEqual(page.row_ids, [10, 20])
        self.assertEqual(
            [(m.row_id, m.distance, m.key) for m in page.matches],
            [(10, 0, "ca"), (20, 1, "ac")],
        )
        self.assertEqual(page.total, 4)  # 10,20,30,50

    def test_full_order_at_cap1_before_mutation(self):
        result = self.index.search("ca", 1)
        self.assertEqual(result.row_ids, [10, 20, 30, 50])
        self.assertEqual(
            [(m.distance, m.key, m.row_id) for m in result.matches],
            [
                (0, "ca", 10),
                (1, "ac", 20),
                (1, "ac", 30),
                (1, "cab", 50),
            ],
        )

    def test_expanded_prefixes_count_is_real_and_pruning_engages(self):
        # Trie 共 8 个前缀节点（含根）。cap=1 时 "abc" 叶支被前沿剪枝
        # 整支跳过，实际展开 7 个前缀；cap=2 时全部 8 个前缀都展开，
        # 但 abc 终端距离 3 仍不命中。
        self.assertEqual(self.index.prefix_count, 8)
        cap1 = self.index.search("ca", 1)
        self.assertEqual(cap1.expanded_prefixes, 7)
        self.assertLess(cap1.expanded_prefixes, cap1.total_prefixes)
        cap2 = self.index.search("ca", 2)
        self.assertEqual(cap2.expanded_prefixes, 8)
        self.assertEqual(cap2.row_ids, [10, 20, 30, 50])
        self.assertNotIn(40, cap2.row_ids)

    def test_old_cursor_reads_old_version_across_commit(self):
        cursor = self.index.open_cursor("ca", 1, page_size=2)

        first = cursor.next_page()
        self.assertEqual(first.row_ids, [10, 20])

        # 写事务：删除 30 与插入 15 在同一事务内整体提交。
        with self.index.transaction() as txn:
            txn.delete(30)
            txn.insert(15, "CA")
        self.assertEqual(self.index.version, 2)

        # 已打开的游标固定旧快照：下一页仍是旧版本的 30、50。
        second = cursor.next_page()
        self.assertEqual(second.row_ids, [30, 50])
        self.assertEqual(
            {m.row_id: (m.word, m.key) for m in second.matches},
            {30: ("AC", "ac"), 50: ("cab", "cab")},
        )

        # 旧游标到此耗尽，再取为空页。
        third = cursor.next_page()
        self.assertEqual(third.row_ids, [])
        self.assertFalse(third.has_more)
        self.assertTrue(cursor.exhausted)

        # 旧游标全量快照仍然是提交前的结果集合。
        self.assertEqual([m.row_id for m in cursor.fetch_all()], [10, 20, 30, 50])

    def test_new_query_order_after_commit_is_10_15_20_50(self):
        with self.index.transaction() as txn:
            txn.delete(30)
            txn.insert(15, "CA")

        result = self.index.search("ca", 1)
        self.assertEqual(result.row_ids, [10, 15, 20, 50])
        self.assertEqual(
            [(m.distance, m.key, m.row_id) for m in result.matches],
            [
                (0, "ca", 10),
                (0, "ca", 15),
                (1, "ac", 20),
                (1, "cab", 50),
            ],
        )

    def test_cap2_still_excludes_row40_after_mutation(self):
        with self.index.transaction() as txn:
            txn.delete(30)
            txn.insert(15, "CA")

        cap2 = self.index.search("ca", 2)
        self.assertEqual(cap2.row_ids, [10, 15, 20, 50])
        self.assertNotIn(40, cap2.row_ids)

        # 直接核对行 40 的规范化键与距离，给出排除的实测证据。
        row40 = self.index.get_row(40)
        self.assertEqual(row40.key, "abc")
        self.assertGreater(edit_distance("ca", row40.key), 2)

    def test_interleaved_cursors_see_independent_versions(self):
        old_cursor = self.index.open_cursor("ca", 1, page_size=2)
        self.assertEqual(old_cursor.next_page().row_ids, [10, 20])

        with self.index.transaction() as txn:
            txn.delete(30)
            txn.insert(15, "CA")

        # 新游标看到新版本；旧游标继续读旧版本。
        new_cursor = self.index.open_cursor("ca", 1, page_size=2)
        self.assertEqual(new_cursor.next_page().row_ids, [10, 15])
        self.assertEqual(new_cursor.next_page().row_ids, [20, 50])
        self.assertEqual(old_cursor.next_page().row_ids, [30, 50])


if __name__ == "__main__":
    unittest.main(verbosity=2)
