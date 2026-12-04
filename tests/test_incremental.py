"""增量提交：每次 commit 后最小键的新增/消失，以及增删改交错。"""

from __future__ import annotations

import unittest

from candidate_keys import CandidateKeyEngine

from oracle import assert_engine_matches_reference


class CommitDiffTest(unittest.TestCase):
    def test_appeared_and_disappeared_across_commits(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])

        # 空表：空列组 () 是最小唯一键。
        first = engine.commit()
        self.assertEqual(first.minimal_keys, ((),))
        self.assertEqual(first.appeared, ((),))
        self.assertEqual(first.disappeared, ())

        # 一行：空列组仍唯一（不足两行）。
        engine.insert(1, [1, 10])
        second = engine.commit()
        self.assertEqual(second.appeared, ())
        self.assertEqual(second.disappeared, ())
        self.assertEqual(second.minimal_keys, ((),))

        # 两行、两列各自唯一：空组消失，(a,) 与 (b,) 出现。
        engine.insert(2, [2, 20])
        third = engine.commit()
        self.assertEqual(third.appeared, ((0,), (1,)))
        self.assertEqual(third.disappeared, ((),))
        self.assertEqual(
            set(third.minimal_keys), {(0,), (1,)}
        )

        # 插入在 a、b 上都与 r2 重复的行：(a,)、(b,) 同时消失，
        # 复合键 (a,b) 也因完全重复而不唯一，全表没有最小键。
        engine.insert(3, [2, 20])
        fourth = engine.commit()
        self.assertEqual(set(fourth.disappeared), {(0,), (1,)})
        self.assertEqual(fourth.appeared, ())
        self.assertEqual(fourth.minimal_keys, ())

        # 删除完全重复的 r3 后：两列重新各自唯一，(a,)、(b,) 都回来。
        engine.delete(3)
        fifth = engine.commit()
        self.assertEqual(set(fifth.appeared), {(0,), (1,)})
        self.assertEqual(fifth.disappeared, ())

        # 再插入只在 a 上重复、b 仍可区分的行：(a,) 消失；
        # b 依旧唯一，故不产生新的复合最小键。
        engine.insert(4, [2, 30])
        sixth = engine.commit()
        self.assertEqual(sixth.disappeared, ((0,),))
        self.assertEqual(sixth.appeared, ())
        self.assertEqual(sixth.minimal_keys, ((1,),))
        # (a,b) 虽然唯一，但只是最小键 (b,) 的超集。
        self.assertTrue(engine.is_unique([0, 1]))
        self.assertNotIn((0, 1), engine.minimal_keys())

        # 删除该冲突行，(a,) 重新成为最小键。
        engine.delete(4)
        seventh = engine.commit()
        self.assertEqual(seventh.appeared, ((0,),))
        self.assertEqual(seventh.disappeared, ())

    def test_composite_key_appears_when_both_singletons_break(self) -> None:
        # 初始两行两列各自唯一 -> 最小键 (a,)、(b,)。
        engine = CandidateKeyEngine(["a", "b"])
        engine.insert(1, [1, 10])
        engine.insert(2, [2, 20])
        engine.commit()

        # r3 在 a 上撞 r2、在 b 上撞 r1，但没有任何两行完全重复：
        #   r2/r3 同 a，r1/r3 同 b
        # 两个单列键同时消失，复合键 (a,b) 成为唯一且最小的键。
        engine.insert(3, [2, 10])
        result = engine.commit()
        self.assertEqual(set(result.disappeared), {(0,), (1,)})
        self.assertEqual(result.appeared, ((0, 1),))
        self.assertEqual(result.minimal_keys, ((0, 1),))
        # 复合键对每一列都能给出冲突证人。
        witnesses = {(w.removed_column, (w.row_a, w.row_b))
                     for w in result.witnesses if w.key == (0, 1)}
        self.assertIn((0, (1, 3)), witnesses)  # 删 a 后 b 上 r1/r3 冲突
        self.assertIn((1, (2, 3)), witnesses)  # 删 b 后 a 上 r2/r3 冲突

    def test_no_change_between_commits(self) -> None:
        engine = CandidateKeyEngine(["a"])
        engine.insert(1, [1])
        engine.insert(2, [2])
        engine.commit()
        result = engine.commit()  # 空事务
        self.assertEqual(result.appeared, ())
        self.assertEqual(result.disappeared, ())
        self.assertEqual(result.minimal_keys, ((0,),))

    def test_commit_without_transaction_auto_opens_empty_tx(self) -> None:
        engine = CandidateKeyEngine(["a"])
        engine.insert(1, [1])
        engine.commit()  # 单行表：最小键为空列组 ()
        # 无活动事务时 commit 自动开启并提交一个空事务：无差异。
        result = engine.commit()
        self.assertEqual(result.appeared, ())
        self.assertEqual(result.disappeared, ())
        self.assertEqual(result.minimal_keys, ((),))


class InsertDeleteInterleaveTest(unittest.TestCase):
    def _build(self) -> tuple[CandidateKeyEngine, dict[int, list]]:
        engine = CandidateKeyEngine(["a", "b", "c"])
        rows: dict[int, list] = {}
        return engine, rows

    def test_interleaved_inserts_and_deletes(self) -> None:
        engine, rows = self._build()
        engine.begin()
        engine.insert(1, [1, 1, 1])
        engine.insert(2, [1, 2, 2])
        engine.insert(3, [2, 2, 3])
        rows.update({1: [1, 1, 1], 2: [1, 2, 2], 3: [2, 2, 3]})
        engine.delete(2)
        del rows[2]
        engine.insert(4, [3, 2, 3])
        rows[4] = [3, 2, 3]
        assert_engine_matches_reference(self, engine, rows)
        engine.commit()

        # 已提交后再做删除/插入，快照差异仍正确。
        engine.delete(4)
        del rows[4]
        engine.insert(5, [9, 9, 9])
        rows[5] = [9, 9, 9]
        assert_engine_matches_reference(self, engine, rows)
        engine.commit()
        assert_engine_matches_reference(self, engine, rows)

    def test_delete_last_duplicate_restores_key(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        engine.insert(1, [1, 1])
        engine.insert(2, [1, 2])
        engine.insert(3, [1, 2])  # 与 r2 完全重复
        self.assertEqual(engine.minimal_keys(), [])  # r2/r3 全列重复
        engine.delete(3)
        # 删除重复行后：b 列两行取值不同（1 vs 2），b 自身唯一且为
        # 最小键；(a,b) 虽是唯一列组但只是 b 的超集，不具最小性。
        self.assertEqual(engine.minimal_keys(), [(1,)])
        self.assertTrue(engine.is_unique([0, 1]))
        self.assertEqual(engine.conflict_pairs([0, 1]), set())
        self.assertEqual(engine.conflict_pairs([0]), {(1, 2)})

    def test_insert_duplicate_row_id_rejected(self) -> None:
        engine = CandidateKeyEngine(["a"])
        engine.insert(1, [1])
        with self.assertRaises(ValueError):
            engine.insert(1, [2])
        with self.assertRaises(KeyError):
            engine.delete(99)

    def test_wrong_arity_rejected(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        with self.assertRaises(ValueError):
            engine.insert(1, [1])
        engine.insert(2, [1, 2])
        with self.assertRaises(ValueError):
            engine.update(2, [1])


class UpdateTest(unittest.TestCase):
    def test_update_removes_old_conflict_and_adds_new(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        engine.insert(1, [1, 10])
        engine.insert(2, [1, 20])
        engine.insert(3, [2, 20])
        # a：r1/r2 冲突；b：r2/r3 冲突；(a,b) 唯一且最小。
        self.assertEqual(engine.minimal_keys(), [(0, 1)])

        engine.update(2, [3, 30])  # r2 改为全新值
        # 现在两列都各自唯一。
        self.assertEqual(engine.minimal_keys(), [(0,), (1,)])
        self.assertEqual(engine.conflict_pairs([0]), set())
        self.assertEqual(engine.conflict_pairs([1]), set())
        self.assertEqual(engine.get_row(2), (3, 30))

    def test_update_creates_duplicate(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        engine.insert(1, [1, 10])
        engine.insert(2, [2, 20])
        self.assertEqual(engine.minimal_keys(), [(0,), (1,)])
        engine.update(2, [1, 10])  # 与 r1 完全重复
        self.assertEqual(engine.minimal_keys(), [])
        self.assertEqual(engine.conflict_pairs([0, 1]), {(1, 2)})

    def test_update_unknown_row_rejected(self) -> None:
        engine = CandidateKeyEngine(["a"])
        with self.assertRaises(KeyError):
            engine.update(7, [1])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
