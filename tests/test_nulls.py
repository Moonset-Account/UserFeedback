"""空值语义：nulls_equal=False（忽略含空行对）与 True（空=空）。"""

from __future__ import annotations

import unittest

from candidate_keys import CandidateKeyEngine

from oracle import assert_engine_matches_reference


class NullIgnoredTest(unittest.TestCase):
    """nulls_equal=False：某列含空时该列不算相等，行对按本列规则被忽略。"""

    def setUp(self) -> None:
        self.engine = CandidateKeyEngine(["a", "b", "c"], nulls_equal=False)
        self.rows = {
            1: [1, None, 100],
            2: [1, None, 200],  # 与 r1：a 相等；b 双方含空被忽略；c 不等
            3: [2, 10, 100],    # 与 r1：c 相等；a、b 不等
        }
        for row_id, values in self.rows.items():
            self.engine.insert(row_id, values)

    def test_null_pair_ignored_per_column(self) -> None:
        # a：r1/r2 相等。
        self.assertEqual(self.engine.conflict_pairs([0]), {(1, 2)})
        # b：两个空值按规则忽略，没有任何冲突行对 -> b 自身唯一。
        self.assertEqual(self.engine.conflict_pairs([1]), set())
        self.assertTrue(self.engine.is_unique([1]))
        # c：r1/r3 相等。
        self.assertEqual(self.engine.conflict_pairs([2]), {(1, 3)})

    def test_minimal_keys_under_null_ignore(self) -> None:
        # b 自身唯一 -> (b,) 是最小键；
        # 此外 (a,c) 上：r1/r2 靠 c 区分，r1/r3 靠 a 区分，r2/r3 全不同，
        # 且删 a 后 c 有 r1/r3 冲突、删 c 后 a 有 r1/r2 冲突，故 (a,c)
        # 同样是最小键（两个不可比较的最小键）。
        self.assertEqual(self.engine.minimal_keys(), [(1,), (0, 2)])
        assert_engine_matches_reference(self, self.engine, self.rows)

    def test_one_sided_null_is_ignored(self) -> None:
        engine = CandidateKeyEngine(["a"], nulls_equal=False)
        engine.insert(1, [None])
        engine.insert(2, [5])
        # 一空一非空：该列上忽略，不产生冲突。
        self.assertEqual(engine.conflict_pairs([0]), set())
        self.assertTrue(engine.is_unique([0]))


class NullsEqualTest(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = CandidateKeyEngine(["a", "b", "c"], nulls_equal=True)
        self.rows = {
            1: [1, None, 100],
            2: [1, None, 200],  # 与 r1：a、b 相等（空=空），c 不等
            3: [2, 10, 100],
        }
        for row_id, values in self.rows.items():
            self.engine.insert(row_id, values)

    def test_nulls_collide(self) -> None:
        # b：r1/r2 两个空值相等 -> 冲突；b 不唯一。
        self.assertEqual(self.engine.conflict_pairs([1]), {(1, 2)})
        self.assertFalse(self.engine.is_unique([1]))
        # (a,b) 上 r1/r2 仍然冲突。
        self.assertEqual(self.engine.conflict_pairs([0, 1]), {(1, 2)})
        self.assertFalse(self.engine.is_unique([0, 1]))

    def test_minimal_keys_with_nulls_equal(self) -> None:
        # 单列：a 有 r1/r2 冲突，b 有 r1/r2 冲突，c 有 r1/r3 冲突。
        # (a,c)：r1/r2 靠 c 区分，r1/r3 靠 a 区分，r2/r3 全不同 -> 唯一且最小。
        # (b,c) 同理唯一且最小。
        self.assertEqual(self.engine.minimal_keys(), [(0, 2), (1, 2)])
        assert_engine_matches_reference(self, self.engine, self.rows)

    def test_witness_for_key_touching_null_column(self) -> None:
        witnesses = {
            (w.removed_column, (w.row_a, w.row_b))
            for w in self.engine.witnesses_for([1, 2])
        }
        # 删去 b -> (c)：r1/r3 在 c 上冲突。
        self.assertIn((1, (1, 3)), witnesses)
        # 删去 c -> (b)：r1/r2 在空值上冲突。
        self.assertIn((2, (1, 2)), witnesses)

    def test_one_sided_null_still_distinct(self) -> None:
        engine = CandidateKeyEngine(["a"], nulls_equal=True)
        engine.insert(1, [None])
        engine.insert(2, [5])
        self.assertEqual(engine.conflict_pairs([0]), set())
        engine.insert(3, [None])
        self.assertEqual(engine.conflict_pairs([0]), {(1, 3)})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
