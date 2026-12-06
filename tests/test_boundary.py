"""补充边界测试：空库、编号不复用、输入校验、零结果袋并。"""

import unittest

from ralgebra import BagUnion, Base, Database, EquiJoin, Project, explain


class TestBoundaryConditions(unittest.TestCase):
    def test_empty_database_plans(self):
        db = Database({"R": ["a", "b"], "S": ["b", "c"]})
        join = EquiJoin(Base("R"), Base("S"), ["b"])
        self.assertEqual(join.run(db), {})
        missing = explain(join, db, (1, 2, 3))
        self.assertFalse(missing.exists())
        self.assertEqual(missing.minimal_deletions, ())

        union = BagUnion(
            Project(Base("R"), ["a"]), Project(Base("R"), ["a"])
        )
        self.assertEqual(union.run(db), {})

    def test_ids_are_monotonic_and_never_reused(self):
        db = Database({"R": ["a", "b"]})
        first = db.insert("R", (1, 10))
        second = db.insert("R", (1, 10))
        db.delete("R", first)
        db.delete("R", second)
        third = db.insert("R", (1, 10))
        self.assertGreater(third, second)
        self.assertGreater(second, first)
        # 历史编号不出现在当前行中。
        self.assertEqual([r.id for r in db.rows("R")], [third])

    def test_input_validation(self):
        db = Database({"R": ["a", "b"]})
        with self.assertRaises(ValueError):
            db.insert("R", (1,))  # 宽度不符
        with self.assertRaises(KeyError):
            db.insert("nope", (1, 2))  # 未知表
        with self.assertRaises(KeyError):
            db.delete("R", 999)  # 编号不存在
        with self.assertRaises(KeyError):
            Project(Base("R"), ["missing"]).run(db)
        with self.assertRaises(KeyError):
            EquiJoin(Base("R"), Base("R"), ["nope"]).run(db)
        with self.assertRaises(ValueError):
            EquiJoin(Base("R"), Base("R"), []).run(db)
        with self.assertRaises(ValueError):
            Project(Base("R"), []).run(db)

    def test_duplicate_schema_columns_rejected(self):
        with self.assertRaises(ValueError):
            Database({"R": ["a", "a"]})

    def test_restrict_keeps_ids_and_counter(self):
        db = Database({"R": ["a"]})
        x = db.insert("R", (1,))
        y = db.insert("R", (1,))
        sub = db.restrict([x])
        self.assertEqual([r.id for r in sub.rows("R")], [x])
        z = sub.insert("R", (2,))
        self.assertGreater(z, y)


if __name__ == "__main__":
    unittest.main()
