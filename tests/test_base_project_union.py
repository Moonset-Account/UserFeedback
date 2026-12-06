"""基表 / 投影 / 袋并的基础行为与边界情况。"""

import unittest

from ralgebra import BagUnion, Base, Database, Project, explain


def build_db():
    db = Database({"R": ["a", "b"], "S": ["a", "b"], "T": ["x"]})
    # 刻意插入两行完全相同的值，验证永久编号区分来源。
    db.insert("R", (1, 9))
    db.insert("R", (1, 9))
    db.insert("R", (2, 8))
    db.insert("S", (1, 9))
    db.insert("S", (3, 7))
    db.insert("T", (5,))
    return db


class TestBaseAndProjection(unittest.TestCase):
    def setUp(self):
        self.db = build_db()

    def test_permanent_ids_distinguish_identical_rows(self):
        rows = self.db.rows("R")
        self.assertEqual([r.values for r in rows], [(1, 9), (1, 9), (2, 8)])
        ids = [r.id for r in rows]
        self.assertEqual(len(ids), len(set(ids)), "id 必须全局唯一")

        results = Base("R").run(self.db)
        r19 = results[(1, 9)]
        self.assertEqual(r19.multiplicity, 2)
        # 相同值的两行是两个不同的单元素来源集合。
        self.assertEqual(
            set(r19.minimal_witnesses),
            {frozenset({ids[0]}), frozenset({ids[1]})},
        )
        self.assertEqual(
            r19.witness_counts,
            {frozenset({ids[0]}): 1, frozenset({ids[1]}): 1},
        )

    def test_projection_keeps_bag_multiplicity_and_provenance(self):
        plan = Project(Base("R"), ["a"])
        results = plan.run(self.db)
        # (1,) 来自两行 -> 多重度 2；(2,) 来自一行 -> 多重度 1。
        self.assertEqual(results[(1,)].multiplicity, 2)
        self.assertEqual(results[(2,)].multiplicity, 1)
        one = results[(1,)]
        self.assertEqual(
            set(one.minimal_witnesses),
            {frozenset({1}), frozenset({2})},
        )
        # 删除任意一行只会让多重度下降，不会让 (1,) 消失。
        self.assertEqual(
            set(one.minimal_deletions),
            {frozenset({1, 2})},
        )

    def test_projection_column_reorder_and_duplicate_column(self):
        plan = Project(Base("R"), ["b", "a", "a"])
        results = plan.run(self.db)
        self.assertEqual(plan.schema(self.db), ["b", "a", "a"])
        self.assertIn((9, 1, 1), results)
        self.assertEqual(results[(9, 1, 1)].multiplicity, 2)

    def test_empty_relation_is_absent_from_results(self):
        db = Database({"E": ["k"]})
        self.assertEqual(Base("E").run(db), {})
        res = explain(Base("E"), db, (42,))
        self.assertFalse(res.exists())
        self.assertEqual(res.multiplicity, 0)
        self.assertEqual(res.minimal_witnesses, ())
        self.assertEqual(res.minimal_deletions, ())


class TestBagUnion(unittest.TestCase):
    def setUp(self):
        self.db = build_db()

    def test_bag_union_adds_multiplicity_and_merges_evidence(self):
        plan = BagUnion(Base("R"), Base("S"))
        results = plan.run(self.db)
        # R 中有两行 (1, 9)、S 中一行 -> 袋并后多重度 3，
        # 三个来源分别是 R 的两个编号与 S 的一个编号。
        r19 = results[(1, 9)]
        self.assertEqual(r19.multiplicity, 3)
        self.assertEqual(
            set(r19.minimal_witnesses),
            {frozenset({1}), frozenset({2}), frozenset({4})},
        )
        # 必须把三处来源全部删掉才能让 (1,9) 消失。
        self.assertEqual(
            set(r19.minimal_deletions), {frozenset({1, 2, 4})}
        )
        # 仅一侧存在的元组照常出现。
        self.assertEqual(results[(2, 8)].multiplicity, 1)
        self.assertEqual(results[(3, 7)].multiplicity, 1)

    def test_union_schema_mismatch_rejected(self):
        plan = BagUnion(Base("R"), Base("T"))
        with self.assertRaises(ValueError):
            plan.run(self.db)

    def test_union_with_empty_side(self):
        db = Database({"R": ["a", "b"], "E": ["a", "b"]})
        db.insert("R", (1, 2))
        results = BagUnion(Base("R"), Base("E")).run(db)
        self.assertEqual(set(results), {(1, 2)})
        self.assertEqual(results[(1, 2)].multiplicity, 1)

        results_rev = BagUnion(Base("E"), Base("R")).run(db)
        self.assertEqual(set(results_rev), {(1, 2)})


if __name__ == "__main__":
    unittest.main()
