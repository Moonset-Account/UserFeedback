"""单行追加 / 撤回的交错执行，以及对任一已给结果的来源复算。"""

import unittest

from ralgebra import Base, Database, EquiJoin, Project, explain


class TestUpdatesAndRecomputation(unittest.TestCase):
    def setUp(self):
        self.db = Database({"R": ["a", "b"], "S": ["b", "c"]})
        self.plan = EquiJoin(Base("R"), Base("S"), ["b"])

    def test_interleaved_inserts_and_deletes(self):
        r1 = self.db.insert("R", (1, 10))
        s1 = self.db.insert("S", (10, 90))
        first = explain(self.plan, self.db, (1, 10, 90))
        self.assertEqual(first.multiplicity, 1)
        self.assertEqual(first.minimal_witnesses, (frozenset({r1, s1}),))

        # 追加重复值的新行：多重度上升，出现新的来源集合。
        r2 = self.db.insert("R", (1, 10))
        second = explain(self.plan, self.db, (1, 10, 90))
        self.assertEqual(second.multiplicity, 2)
        self.assertEqual(
            set(second.minimal_witnesses),
            {frozenset({r1, s1}), frozenset({r2, s1})},
        )

        # 撤回 r1：对应派生消失，编号不复用。
        self.db.delete("R", r1)
        third = explain(self.plan, self.db, (1, 10, 90))
        self.assertEqual(third.multiplicity, 1)
        self.assertEqual(third.minimal_witnesses, (frozenset({r2, s1}),))

        # 新插入获得全新编号，且大于历史编号。
        r3 = self.db.insert("R", (1, 10))
        self.assertNotEqual(r3, r1)
        self.assertGreater(r3, r2)
        fourth = explain(self.plan, self.db, (1, 10, 90))
        self.assertEqual(fourth.multiplicity, 2)

        # 撤回最后一个 S 行后元组彻底消失。
        self.db.delete("S", s1)
        gone = explain(self.plan, self.db, (1, 10, 90))
        self.assertFalse(gone.exists())
        self.assertEqual(gone.multiplicity, 0)
        self.assertEqual(gone.minimal_witnesses, ())
        self.assertEqual(gone.minimal_deletions, ())

    def test_double_delete_raises_and_keeps_state(self):
        rid = self.db.insert("R", (1, 10))
        self.db.delete("R", rid)
        with self.assertRaises(KeyError):
            self.db.delete("R", rid)
        # 状态未被失败操作破坏。
        self.assertEqual(self.db.rows("R"), [])

    def test_explain_unknown_tuple_versus_full_run_consistency(self):
        self.db.insert("R", (1, 10))
        self.db.insert("S", (10, 90))
        full = self.plan.run(self.db)
        for tup, result in full.items():
            again = explain(self.plan, self.db, tup)
            self.assertEqual(again, result)
        # 任意给定但不存在的元组也能复算，得到零证据结果。
        missing = explain(self.plan, self.db, (9, 9, 9))
        self.assertEqual(missing.multiplicity, 0)
        self.assertFalse(missing.exists())

    def test_projection_recompute_after_delete(self):
        db = Database({"R": ["a", "b"]})
        x = db.insert("R", (1, 1))
        y = db.insert("R", (1, 2))
        plan = Project(Base("R"), ["a"])
        self.assertEqual(explain(plan, db, (1,)).multiplicity, 2)
        db.delete("R", x)
        res = explain(plan, db, (1,))
        self.assertEqual(res.multiplicity, 1)
        self.assertEqual(res.minimal_witnesses, (frozenset({y}),))
        db.delete("R", y)
        self.assertFalse(explain(plan, db, (1,)).exists())

    def test_restrict_helper_simulates_deletions_without_mutation(self):
        db = Database({"R": ["a", "b"], "S": ["b", "c"]})
        r1 = db.insert("R", (1, 10))
        r2 = db.insert("R", (1, 10))
        s1 = db.insert("S", (10, 90))
        sub = db.restrict([r2, s1])  # 模拟删除 r1
        # 原库不变。
        self.assertEqual(len(db.rows("R")), 2)
        res = explain(self.plan, sub, (1, 10, 90))
        self.assertEqual(res.multiplicity, 1)
        self.assertEqual(res.minimal_witnesses, (frozenset({r2, s1}),))
        # 编号在拷贝中保持不变且不被复用。
        new_id = sub.insert("R", (1, 10))
        self.assertGreater(new_id, max(r1, r2, s1))


if __name__ == "__main__":
    unittest.main()
