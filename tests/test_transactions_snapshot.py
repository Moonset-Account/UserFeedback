"""写事务整体提交 / 整体回滚，以及游标快照隔离测试。"""

import pathlib
import sys
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictionary_index import (  # noqa: E402
    DictionaryIndex,
    DuplicateRowError,
    RowNotFoundError,
)


class TransactionAtomicityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.idx = DictionaryIndex([(1, "alpha"), (2, "beta")])

    def test_successful_transaction_publishes_all_changes_atomically(self):
        self.assertEqual(self.idx.version, 1)
        with self.idx.transaction() as txn:
            txn.insert(3, "gamma")
            txn.delete(2)
            # 事务提交前，已提交版本不受草稿影响：行 2 仍可读。
            self.assertEqual(self.idx.row_count, 2)
            self.assertEqual(self.idx.get_row(2).word, "beta")

        self.assertEqual(self.idx.version, 2)
        self.assertEqual(self.idx.row_count, 2)  # +1 -1
        self.assertEqual([r.row_id for r in self.idx.rows()], [1, 3])
        self.assertEqual(self.idx.get_row(3).word, "gamma")
        with self.assertRaises(RowNotFoundError):
            self.idx.get_row(2)

    def test_failed_transaction_rolls_back_everything(self):
        with self.assertRaises(RuntimeError):
            with self.idx.transaction() as txn:
                txn.insert(3, "gamma")
                txn.insert(4, "delta")
                txn.delete(1)
                raise RuntimeError("simulated failure")

        # 草稿中的全部增删都未发布。
        self.assertEqual(self.idx.version, 1)
        self.assertEqual(self.idx.row_count, 2)
        self.assertEqual([r.row_id for r in self.idx.rows()], [1, 2])
        self.assertEqual(self.idx.get_row(1).word, "alpha")

    def test_explicit_commit_then_context_exit_does_not_republish(self):
        with self.idx.transaction() as txn:
            txn.insert(9, "nine")
            snap = txn.commit()
            self.assertEqual(snap.version, 2)
            self.assertTrue(txn.committed)
        # 上下文退出时发现已提交，不会再次发布或递增版本。
        self.assertEqual(self.idx.version, 2)
        self.assertEqual(self.idx.get_row(9).word, "nine")

        with self.idx.transaction() as t:
            t.insert(10, "ten")
            t.commit()
        self.assertEqual(self.idx.version, 3)
        self.assertEqual(self.idx.get_row(10).word, "ten")
        self.assertEqual(self.idx.get_row(9).word, "nine")

    def test_explicit_rollback_discards_draft(self):
        with self.idx.transaction() as txn:
            txn.insert(5, "five")
            txn.rollback()
        self.assertEqual(self.idx.version, 1)
        self.assertEqual(self.idx.row_count, 2)

    def test_duplicate_row_id_rejected(self):
        with self.assertRaises(DuplicateRowError):
            self.idx.insert(1, "dup")
        with self.idx.transaction() as txn:
            txn.insert(7, "seven")
            with self.assertRaises(DuplicateRowError):
                txn.insert(7, "again")
            with self.assertRaises(DuplicateRowError):
                txn.insert(1, "existing")

    def test_delete_missing_row_rejected(self):
        with self.assertRaises(RowNotFoundError):
            self.idx.delete(999)
        with self.assertRaises(RowNotFoundError):
            with self.idx.transaction() as txn:
                txn.delete(999)

    def test_autocommit_helpers(self):
        row = self.idx.insert(42, "CA")
        self.assertEqual(row.key, "ca")
        self.assertEqual(self.idx.version, 2)
        deleted = self.idx.delete(42)
        self.assertEqual(deleted.word, "CA")
        self.assertEqual(self.idx.version, 3)
        self.assertEqual(self.idx.row_count, 2)

    def test_replace_all_is_single_atomic_snapshot(self):
        snap = self.idx.replace_all([(10, "CA"), (20, "ac")])
        self.assertEqual(snap.version, 2)
        self.assertEqual([r.row_id for r in self.idx.rows()], [10, 20])


class CursorSnapshotIsolationTests(unittest.TestCase):
    def test_cursor_pins_snapshot_across_multiple_commits(self):
        idx = DictionaryIndex([(10, "CA"), (20, "ac"), (30, "AC"), (40, "abc"), (50, "cab")])
        old = idx.open_cursor("ca", 1, page_size=2)
        self.assertEqual(old.next_page().row_ids, [10, 20])

        with idx.transaction() as txn:
            txn.delete(30)
            txn.insert(15, "CA")
        with idx.transaction() as txn:
            txn.insert(60, "cad")  # key "cad", distance 1 from ca
        self.assertEqual(idx.version, 3)

        # 旧游标仍读最初版本：剩余页 [30,50]，全量仍是旧四行。
        self.assertEqual(old.next_page().row_ids, [30, 50])
        self.assertEqual([m.row_id for m in old.fetch_all()], [10, 20, 30, 50])

        # 当前版本的新查询包含新行 15、60，且不再有 30。
        current = idx.search("ca", 1)
        self.assertEqual(current.row_ids, [10, 15, 20, 50, 60])

    def test_cursor_does_not_mutate_other_cursors(self):
        idx = DictionaryIndex([(1, "ca"), (2, "ca"), (3, "ca")])
        c1 = idx.open_cursor("ca", 0, page_size=1)
        c2 = idx.open_cursor("ca", 0, page_size=2)
        self.assertEqual(c1.next_page().row_ids, [1])
        self.assertEqual(c2.next_page().row_ids, [1, 2])
        self.assertEqual(c1.next_page().row_ids, [2])
        self.assertEqual(c2.next_page().row_ids, [3])

    def test_concurrent_readers_see_consistent_snapshot_during_commit(self):
        # 简单并发烟雾测试：提交线程持续增删，读线程反复查询不应抛异常，
        # 且每次 search 返回的 total 与该快照版本一致（排序结果自洽）。
        idx = DictionaryIndex([(i, f"word{i}") for i in range(50)])
        errors: list[BaseException] = []
        stop = threading.Event()

        def reader() -> None:
            try:
                while not stop.is_set():
                    page = idx.search("word", 3)
                    ids = page.row_ids
                    self.assertEqual(ids, sorted(ids))
                    for m in page.matches:
                        self.assertGreaterEqual(m.distance, 0)
            except BaseException as exc:  # pragma: no cover - 失败时记录
                errors.append(exc)

        t = threading.Thread(target=reader)
        t.start()
        try:
            for i in range(100):
                with idx.transaction() as txn:
                    txn.insert(1000 + i, f"new{i}")
                    if i % 3 == 0:
                        txn.delete(i % 50)
        finally:
            stop.set()
            t.join(timeout=10)
        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
