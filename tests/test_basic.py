"""正常场景：最小键发现、包含意义下的最小性、证人与归并表。"""

from __future__ import annotations

import unittest

from candidate_keys import CandidateKeyEngine, KeyWitness

from oracle import assert_engine_matches_reference


class BasicDiscoveryTest(unittest.TestCase):
    def setUp(self) -> None:
        # 三列 a,b,c；
        #   r1/r2：a、c 相等，b 不同
        #   r1/r3：a、b 相等，c 不同
        #   r2/r3：仅 a 相等
        # 单列均不唯一；(a,b) 无法区分 r1/r3，(a,c) 无法区分 r1/r2，
        # 唯一最小键为 (b,c)。
        self.engine = CandidateKeyEngine(["a", "b", "c"])
        self.rows = {
            1: [1, 10, 100],
            2: [1, 20, 100],
            3: [1, 10, 200],
        }
        for row_id, values in self.rows.items():
            self.engine.insert(row_id, values)

    def test_minimal_keys(self) -> None:
        self.assertEqual(self.engine.minimal_keys(), [(1, 2)])
        self.assertEqual(self.engine.minimal_key_masks(), [0b110])

    def test_uniqueness_partial_order(self) -> None:
        # 单列都不唯一。
        for col in (0, 1, 2):
            self.assertFalse(self.engine.is_unique([col]))
        # 含 a 的两列组也不唯一。
        self.assertFalse(self.engine.is_unique([0, 1]))
        self.assertFalse(self.engine.is_unique([0, 2]))
        # 最小键唯一；其任意超集也唯一（包含意义）。
        self.assertTrue(self.engine.is_unique([1, 2]))
        self.assertTrue(self.engine.is_unique([0, 1, 2]))
        # 非最小但唯一的超集不会被报为最小键。
        self.assertNotIn((0, 1, 2), self.engine.minimal_keys())

    def test_conflict_pairs(self) -> None:
        # 列 a 三行全相等。
        self.assertEqual(
            self.engine.conflict_pairs([0]), {(1, 2), (1, 3), (2, 3)}
        )
        # (b,c) 无冲突。
        self.assertEqual(self.engine.conflict_pairs([1, 2]), set())
        # 列 b：r1 与 r3 相等；列 c：r1 与 r2 相等。
        self.assertEqual(self.engine.conflict_pairs([1]), {(1, 3)})
        self.assertEqual(self.engine.conflict_pairs([2]), {(1, 2)})

    def test_witnesses_point_to_real_conflicts(self) -> None:
        witnesses = self.engine.witnesses_for([1, 2])
        self.assertEqual(len(witnesses), 2)
        by_removed = {w.removed_column: w for w in witnesses}
        # 删去 b -> 只剩 c：r1、r2 在 c 上冲突。
        w_b = by_removed[1]
        self.assertIsInstance(w_b, KeyWitness)
        self.assertEqual((w_b.row_a, w_b.row_b), (1, 2))
        self.assertIn((1, 2), self.engine.conflict_pairs([2]))
        # 删去 c -> 只剩 b：r1、r3 在 b 上冲突。
        w_c = by_removed[2]
        self.assertEqual((w_c.row_a, w_c.row_b), (1, 3))
        self.assertIn((1, 3), self.engine.conflict_pairs([1]))
        # 证人行确实在去掉该列后的列组上取值相同。
        rows = self.rows
        self.assertEqual(rows[w_b.row_a][2], rows[w_b.row_b][2])
        self.assertEqual(rows[w_c.row_a][1], rows[w_c.row_b][1])

    def test_matches_reference_oracle(self) -> None:
        assert_engine_matches_reference(self, self.engine, self.rows)

    def test_all_witnesses_cover_every_column(self) -> None:
        witnesses = self.engine.all_witnesses()
        self.assertEqual({w.key for w in witnesses}, {(1, 2)})
        self.assertEqual({w.removed_column for w in witnesses}, {1, 2})


class MergeTableTest(unittest.TestCase):
    def test_per_column_merge_tables_by_index_and_name(self) -> None:
        engine = CandidateKeyEngine(
            ["k", "v"],
            merge_tables={
                0: {1: "x", 2: "x"},
                "v": {"p": "P", "q": "P"},
            },
        )
        engine.insert(1, [1, "p"])
        engine.insert(2, [2, "q"])
        engine.insert(3, [3, "r"])
        rows = {
            1: [1, "p"],
            2: [2, "q"],
            3: [3, "r"],
        }
        # 归并后 r1、r2 在两列上都相等（k: 1/2->x；v: p/q->P），
        # r3 与二者均不同。因此任何列组都无法区分 r1、r2，全表无键。
        self.assertEqual(engine.minimal_keys(), [])
        pairs_k = engine.conflict_pairs([0])
        self.assertEqual(pairs_k, {(1, 2)})
        self.assertEqual(engine.conflict_pairs([1]), {(1, 2)})
        self.assertEqual(engine.conflict_pairs([0, 1]), {(1, 2)})
        assert_engine_matches_reference(self, engine, rows)

    def test_merge_table_does_not_affect_unmapped_values(self) -> None:
        engine = CandidateKeyEngine(["a"], merge_tables={0: {1: 9}})
        engine.insert(1, [1])
        engine.insert(2, [9])  # 原始 9 未登记归并，保持自身
        engine.insert(3, [2])
        # 1 -> 9，与原始 9 相等；2 独立。
        self.assertEqual(engine.conflict_pairs([0]), {(1, 2)})
        self.assertFalse(engine.is_unique([0]))

    def test_unknown_merge_column_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CandidateKeyEngine(["a"], merge_tables={5: {}})
        with self.assertRaises(ValueError):
            CandidateKeyEngine(["a"], merge_tables={"nope": {}})


class DistinctRowsTest(unittest.TestCase):
    def test_each_single_column_is_a_key(self) -> None:
        engine = CandidateKeyEngine(["a", "b", "c"])
        rows = {
            1: [1, 4, 7],
            2: [2, 5, 8],
            3: [3, 6, 9],
        }
        for row_id, values in rows.items():
            engine.insert(row_id, values)
        # 每列自身唯一 -> 三个最小键，全部是单列。
        self.assertEqual(engine.minimal_keys(), [(0,), (1,), (2,)])
        for col in range(3):
            self.assertTrue(engine.is_unique([col]))
            # 单列键删列后是空列组；多行表上空组不唯一，应给证人。
            witnesses = engine.witnesses_for([col])
            self.assertEqual(len(witnesses), 1)
            witness = witnesses[0]
            self.assertEqual(witness.removed_column, col)
            self.assertIn(
                (witness.row_a, witness.row_b), engine.conflict_pairs([])
            )
        # 空列组在多行表上不唯一（任意行对都冲突）。
        self.assertFalse(engine.is_unique([]))
        assert_engine_matches_reference(self, engine, rows)


class DuplicateRowsTest(unittest.TestCase):
    def test_fully_duplicate_rows_no_key_exists(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        engine.insert(1, [7, 8])
        engine.insert(2, [7, 8])
        self.assertEqual(engine.minimal_keys(), [])
        # 全列组也冲突。
        self.assertFalse(engine.is_unique([0, 1]))
        self.assertEqual(engine.conflict_pairs([0, 1]), {(1, 2)})
        with self.assertRaises(ValueError):
            engine.witnesses_for([0, 1])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
