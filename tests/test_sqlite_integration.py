"""与标准库 sqlite3 词典表的衔接测试（本地内存库，无网络、无第三方依赖）。

索引模块本身只依赖 ``(行号, 原词)`` 序列，因此可以直接由数据库游标结果
构建；本测试验证该接入路径以及“表变更后用 replace_all 重建版本”的用法。
题面要求的事务/游标快照语义由 DictionaryIndex 自身提供，
见 test_transactions_snapshot.py 与 test_prompt_scenario.py。
"""

import pathlib
import sqlite3
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictionary_index import DictionaryIndex  # noqa: E402


def build_sqlite_table() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE dictionary (row_id INTEGER PRIMARY KEY, word TEXT NOT NULL)")
    conn.executemany(
        "INSERT INTO dictionary (row_id, word) VALUES (?, ?)",
        [(10, "CA"), (20, "ac"), (30, "AC"), (40, "abc"), (50, "cab")],
    )
    conn.commit()
    return conn


class SqliteIntegrationTests(unittest.TestCase):
    def test_build_index_directly_from_db_rows(self):
        conn = build_sqlite_table()
        try:
            rows = conn.execute("SELECT row_id, word FROM dictionary ORDER BY row_id").fetchall()
            self.assertEqual(rows[0], (10, "CA"))
            index = DictionaryIndex(rows)
            page = index.search("ca", 1, limit=2)
            self.assertEqual(page.row_ids, [10, 20])
            self.assertEqual(index.search("ca", 1).row_ids, [10, 20, 30, 50])
        finally:
            conn.close()

    def test_db_transaction_then_reload_replace_all(self):
        conn = build_sqlite_table()
        try:
            # 在数据库侧完成题面的删 30 / 插 15（一个 sqlite 事务整体提交）。
            with conn:  # sqlite3 上下文管理器负责 commit/rollback
                conn.execute("DELETE FROM dictionary WHERE row_id = 30")
                conn.execute("INSERT INTO dictionary (row_id, word) VALUES (15, 'CA')")

            rows = conn.execute("SELECT row_id, word FROM dictionary").fetchall()
            index = DictionaryIndex(
                [(rid, word) for rid, word in rows]
            )
            self.assertEqual(index.search("ca", 1).row_ids, [10, 15, 20, 50])
            cap2 = index.search("ca", 2)
            self.assertNotIn(40, cap2.row_ids)
        finally:
            conn.close()

    def test_index_cursor_snapshot_independent_of_later_db_reload(self):
        conn = build_sqlite_table()
        try:
            index = DictionaryIndex(
                conn.execute("SELECT row_id, word FROM dictionary").fetchall()
            )
            cursor = index.open_cursor("ca", 1, page_size=2)
            self.assertEqual(cursor.next_page().row_ids, [10, 20])

            # 数据库与索引各自演进：重建索引为新版本不影响已打开游标。
            with conn:
                conn.execute("DELETE FROM dictionary WHERE row_id = 30")
                conn.execute("INSERT INTO dictionary (row_id, word) VALUES (15, 'CA')")
            new_rows = conn.execute("SELECT row_id, word FROM dictionary").fetchall()
            index.replace_all(new_rows)

            self.assertEqual(cursor.next_page().row_ids, [30, 50])
            self.assertEqual(index.search("ca", 1).row_ids, [10, 15, 20, 50])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
