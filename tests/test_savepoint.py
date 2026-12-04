"""保存点与回滚：嵌套保存点、删行证据清除、更新回滚。"""

from __future__ import annotations

import unittest

from candidate_keys import CandidateKeyEngine

from oracle import assert_engine_matches_reference


class RollbackTest(unittest.TestCase):
    def _committed_state(self) -> tuple[CandidateKeyEngine, dict[int, list]]:
        engine = CandidateKeyEngine(["a", "b", "c"])
        rows = {
            1: [1, 10, 100],
            2: [1, 20, 200],
            3: [2, 20, 300],
        }
        for row_id, values in rows.items():
            engine.insert(row_id, values)
        engine.commit()
        return engine, rows

    def test_rollback_insert(self) -> None:
        engine, rows = self._committed_state()
        engine.insert(4, [9, 99, 999])
        self.assertEqual(engine.row_count(), 4)
        engine.rollback()
        self.assertEqual(engine.row_count(), 3)
        assert_engine_matches_reference(self, engine, rows)
        # 回滚后提交不应产生任何差异。
        result = engine.commit()
        self.assertEqual(result.appeared, ())
        self.assertEqual(result.disappeared, ())

    def test_rollback_delete_leaves_no_stale_key_evidence(self) -> None:
        engine, rows = self._committed_state()
        # 初始：a 上 r1/r2 冲突，b 上 r2/r3 冲突，(a,b) 等为候选。
        self.assertIn((1, 2), engine.conflict_pairs([0]))
        keys_before_delete = set(engine.minimal_keys())
        full_conflicts_before = {
            mask: set(pairs) for mask, pairs in engine._conflicts.items()  # noqa: SLF001
        }

        engine.begin("sp1")
        engine.delete(2)  # 删除后 r1/r2 的全部冲突证据必须消失
        self.assertNotIn((1, 2), engine.conflict_pairs([0]))
        # 删行可能让某些列组变成唯一（产生"新键证据"）。
        keys_after_delete = set(engine.minimal_keys())
        self.assertIsInstance(keys_after_delete, set)
        engine.rollback("sp1")

        # 回滚后：行恢复，r1/r2 的冲突证据也必须精确恢复，
        # 不能保留删除期间形成的键结论。
        self.assertEqual(engine.row_count(), 3)
        self.assertIn((1, 2), engine.conflict_pairs([0]))
        self.assertEqual(set(engine.minimal_keys()), keys_before_delete)
        # 白盒核对：每个列组的冲突集都与删除前逐位一致。
        for mask, pairs in full_conflicts_before.items():
            self.assertEqual(engine._conflicts[mask], pairs)  # noqa: SLF001
        assert_engine_matches_reference(self, engine, rows)
        result = engine.commit()
        self.assertEqual(result.appeared, ())
        self.assertEqual(result.disappeared, ())

    def test_rollback_update_restores_old_conflicts(self) -> None:
        engine, rows = self._committed_state()
        before = engine.minimal_keys()
        engine.update(2, [9, 99, 999])
        self.assertNotEqual(engine.minimal_keys(), before)
        engine.rollback()
        self.assertEqual(engine.get_row(2), tuple(rows[2]))
        self.assertEqual(engine.minimal_keys(), before)
        assert_engine_matches_reference(self, engine, rows)

    def test_nested_savepoints_partial_rollback(self) -> None:
        engine, rows = self._committed_state()
        engine.begin("outer")
        engine.insert(4, [4, 40, 400])
        rows[4] = [4, 40, 400]

        engine.begin("inner")
        engine.insert(5, [5, 50, 500])
        transient_rows = dict(rows)
        transient_rows[5] = [5, 50, 500]
        assert_engine_matches_reference(self, engine, transient_rows)
        engine.rollback("inner")  # 只撤销内层

        # r5 消失，r4 保留。
        self.assertEqual(engine.row_count(), 4)
        with self.assertRaises(KeyError):
            engine.get_row(5)
        assert_engine_matches_reference(self, engine, rows)

        engine.rollback("outer")  # 再撤销外层
        del rows[4]
        assert_engine_matches_reference(self, engine, rows)

    def test_rollback_unknown_savepoint_rejected(self) -> None:
        engine, _ = self._committed_state()
        engine.begin("sp")
        with self.assertRaises(ValueError):
            engine.rollback("missing")
        engine.rollback("sp")

    def test_rollback_without_transaction_rejected(self) -> None:
        engine, _ = self._committed_state()
        with self.assertRaises(ValueError):
            engine.rollback()

    def test_deleted_row_leaves_zero_evidence_even_before_rollback(self) -> None:
        """题面硬要求：删除后任何列组都不得保留该行的冲突证据。"""
        engine, rows = self._committed_state()
        touched_before = {
            mask
            for mask, pairs in engine._conflicts.items()  # noqa: SLF001
            if any(2 in pair for pair in pairs)
        }
        self.assertTrue(touched_before)  # 提交态下行 2 确实参与冲突

        engine.begin("sp")
        engine.delete(2)
        touched_during = {
            mask
            for mask, pairs in engine._conflicts.items()  # noqa: SLF001
            if any(2 in pair for pair in pairs)
        }
        self.assertEqual(touched_during, set())  # 删除期间零残留

        engine.rollback("sp")
        touched_after = {
            mask
            for mask, pairs in engine._conflicts.items()  # noqa: SLF001
            if any(2 in pair for pair in pairs)
        }
        self.assertEqual(touched_after, touched_before)  # 回滚后精确恢复

    def test_rollback_mixed_journal_ordering(self) -> None:
        """同一事务内插入、更新、删除交错后整体回滚，逆序日志必须自洽。"""
        engine, rows = self._committed_state()
        snapshot = {rid: list(v) for rid, v in rows.items()}
        engine.begin()
        engine.insert(4, [4, 40, 400])
        engine.update(1, [8, 80, 800])
        engine.delete(3)
        engine.insert(5, [5, 50, 500])
        engine.update(4, [6, 60, 600])
        self.assertEqual(engine.row_count(), 4)  # 3 + 2 插入 - 1 删除
        engine.rollback()
        assert_engine_matches_reference(self, engine, snapshot)
        self.assertEqual(engine.get_row(1), tuple(snapshot[1]))
        with self.assertRaises(KeyError):
            engine.get_row(4)

    def test_commit_clears_savepoints(self) -> None:
        engine, _ = self._committed_state()
        engine.begin("sp")
        engine.insert(4, [4, 40, 400])
        engine.commit()
        # 提交后保存点已清空，无法再回滚。
        with self.assertRaises(ValueError):
            engine.rollback("sp")
        with self.assertRaises(ValueError):
            engine.rollback()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
