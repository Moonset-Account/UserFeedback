"""边界条件：16 列上限、空表/单行表、列数与列索引校验。"""

from __future__ import annotations

import unittest

from candidate_keys import CandidateKeyEngine

from oracle import assert_engine_matches_reference


class SixteenColumnsTest(unittest.TestCase):
    def test_sixteen_distinct_columns(self) -> None:
        names = [f"c{i}" for i in range(16)]
        engine = CandidateKeyEngine(names)
        self.assertEqual(engine.n, 16)
        # 全部 2^16 个列组都有独立冲突集容器。
        self.assertEqual(len(engine._conflicts), 1 << 16)  # noqa: SLF001

        rows = {
            1: list(range(16)),
            2: list(range(16, 32)),
        }
        engine.insert(1, rows[1])
        engine.insert(2, rows[2])
        # 两行在所有 16 列上都不同 -> 16 个单列最小键。
        self.assertEqual(engine.minimal_keys(), [(i,) for i in range(16)])
        assert_engine_matches_reference(self, engine, rows)

    def test_sixteen_columns_single_duplicate_pair(self) -> None:
        names = [f"c{i}" for i in range(16)]
        engine = CandidateKeyEngine(names)
        row1 = [0] * 16
        row2 = [0] * 15 + [1]  # 仅最后一列不同
        engine.insert(1, row1)
        engine.insert(2, row2)
        # 前 15 列各自冲突；最后一列唯一 -> 唯一最小键是 (15,)。
        self.assertEqual(engine.minimal_keys(), [(15,)])
        witnesses = engine.witnesses_for([15])
        self.assertEqual(len(witnesses), 1)
        self.assertEqual((witnesses[0].row_a, witnesses[0].row_b), (1, 2))
        # 前 15 列的冲突集都包含该对。
        for col in range(15):
            self.assertIn((1, 2), engine.conflict_pairs([col]))

    def test_more_than_sixteen_columns_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CandidateKeyEngine([f"c{i}" for i in range(17)])

    def test_zero_columns_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CandidateKeyEngine([])


class SmallTableTest(unittest.TestCase):
    def test_empty_table_empty_group_is_minimal(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        self.assertEqual(engine.minimal_keys(), [()])
        self.assertTrue(engine.is_unique([]))
        self.assertTrue(engine.is_unique([0, 1]))
        # 空表没有证人可给。
        self.assertEqual(engine.all_witnesses(), [])

    def test_single_row_empty_group_stays_minimal(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        engine.insert(1, [None, 5])
        self.assertEqual(engine.minimal_keys(), [()])
        self.assertTrue(engine.is_unique([]))
        result = engine.commit()
        self.assertEqual(result.minimal_keys, ((),))

    def test_second_row_destroys_empty_group_key(self) -> None:
        engine = CandidateKeyEngine(["a"])
        engine.insert(1, [1])
        engine.commit()
        engine.insert(2, [2])
        result = engine.commit()
        self.assertEqual(result.disappeared, ((),))
        self.assertEqual(result.appeared, ((0,),))


class ColumnValidationTest(unittest.TestCase):
    def test_out_of_range_column_rejected(self) -> None:
        engine = CandidateKeyEngine(["a", "b"])
        with self.assertRaises(ValueError):
            engine.is_unique([2])
        with self.assertRaises(ValueError):
            engine.conflict_pairs([-1])

    def test_get_unknown_row_rejected(self) -> None:
        engine = CandidateKeyEngine(["a"])
        with self.assertRaises(KeyError):
            engine.get_row(42)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
