import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evidence_reconcile.solver import IntSolver


class TestFeasibility(unittest.TestCase):
    def test_simple_feasible(self):
        s = IntSolver()
        s.add_var("x", 0, 10)
        s.add_var("y", 0, 10)
        s.add_con(["x", "y"], lo=4, hi=6)
        self.assertTrue(s.feasible())

    def test_infeasible_sum_too_large(self):
        s = IntSolver()
        s.add_var("x", 0, 2)
        s.add_var("y", 0, 2)
        s.add_con(["x", "y"], lo=5)
        self.assertFalse(s.feasible())

    def test_infeasible_sum_too_small(self):
        s = IntSolver()
        s.add_var("x", 5, 10)
        s.add_var("y", 5, 10)
        s.add_con(["x", "y"], hi=9)
        self.assertFalse(s.feasible())

    def test_empty_terms_constraint(self):
        s = IntSolver()
        s.add_var("x", 0, 1)
        s.add_con([], lo=1)
        self.assertFalse(s.feasible())
        s2 = IntSolver()
        s2.add_var("x", 0, 1)
        s2.add_con([], lo=0, hi=0)
        self.assertTrue(s2.feasible())

    def test_one_sided_constraints(self):
        s = IntSolver()
        s.add_var("x", 0, 10)
        s.add_con(["x"], hi=3)
        self.assertTrue(s.feasible())
        self.assertEqual(s.bound_of(["x"], minimize=False), 3)
        s2 = IntSolver()
        s2.add_var("x", 0, 10)
        s2.add_con(["x"], lo=7)
        self.assertEqual(s2.bound_of(["x"], minimize=True), 7)

    def test_extra_constraint(self):
        s = IntSolver()
        s.add_var("x", 0, 10)
        self.assertTrue(s.feasible_with_sum(["x"], 4, 6))
        self.assertFalse(s.feasible_with_sum(["x"], 11, 12))

    def test_duplicate_var_rejected(self):
        s = IntSolver()
        s.add_var("x", 0, 1)
        with self.assertRaises(ValueError):
            s.add_var("x", 0, 1)


class TestBoundInference(unittest.TestCase):
    def test_bounds_propagation(self):
        s = IntSolver()
        s.add_var("x", 0, 10)
        s.add_var("y", 0, 10)
        s.add_con(["x", "y"], lo=4, hi=6)
        self.assertEqual(s.bound_of(["x"], minimize=True), 0)
        self.assertEqual(s.bound_of(["x"], minimize=False), 6)
        self.assertEqual(s.bound_of(["x", "y"], minimize=True), 4)
        self.assertEqual(s.bound_of(["x", "y"], minimize=False), 6)

    def test_equality_forces_bounds(self):
        s = IntSolver()
        s.add_var("x", 0, 4)
        s.add_var("y", 0, 100)
        s.add_con(["x", "y"], lo=10, hi=10)
        self.assertEqual(s.bound_of(["y"], minimize=True), 6)
        self.assertEqual(s.bound_of(["y"], minimize=False), 10)

    def test_shared_difference_cancels(self):
        # 同一偏差变量 d 与同一皮重 t 出现在两条约束中：x - y 被精确夹出。
        s = IntSolver()
        s.add_var("x", 0, 100)
        s.add_var("y", 0, 100)
        s.add_var("t", 0, 100)
        s.add_var("d", -2, 2)
        s.add_con(["t"], lo=10, hi=10)          # 皮重已知为 10
        s.add_con(["x", "t", "d"], lo=50, hi=50)  # x = 40 - d
        s.add_con(["y", "t", "d"], lo=30, hi=30)  # y = 20 - d
        self.assertEqual(s.bound_of(["x"], minimize=True), 38)
        self.assertEqual(s.bound_of(["x"], minimize=False), 42)
        # x 与 y 通过共享 d 联动：x=40 时 y 必为 20。
        self.assertTrue(s.feasible(extra=[
            ((s.index_of("x"),), 40, 40, None),
            ((s.index_of("y"),), 20, 20, None),
        ]))
        self.assertFalse(s.feasible(extra=[
            ((s.index_of("x"),), 40, 40, None),
            ((s.index_of("y"),), 21, 21, None),
        ]))

    def test_bound_of_infeasible_returns_none(self):
        s = IntSolver()
        s.add_var("x", 0, 1)
        s.add_con(["x"], lo=5)
        self.assertIsNone(s.bound_of(["x"], minimize=True))


class TestMinimalConflict(unittest.TestCase):
    def test_minimal_conflict_excludes_redundant(self):
        s = IntSolver()
        s.add_var("x", 0, 2)
        s.add_var("y", 0, 2)
        s.add_con(["x", "y"], hi=2, label="c1")
        s.add_con(["x"], lo=2, label="c2")
        s.add_con(["y"], lo=2, label="c3")
        s.add_con(["x"], hi=2, label="c4-redundant")
        self.assertFalse(s.feasible())
        labels = {s.constraint_label(i) for i in s.minimal_conflict()}
        self.assertEqual(labels, {"c1", "c2", "c3"})

    def test_minimal_conflict_empty_when_feasible(self):
        s = IntSolver()
        s.add_var("x", 0, 2)
        s.add_con(["x"], lo=1)
        self.assertEqual(s.minimal_conflict(), [])


if __name__ == "__main__":
    unittest.main()
