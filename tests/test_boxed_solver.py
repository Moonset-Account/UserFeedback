import unittest
from fractions import Fraction

from config_preflight.boxed_solver import BoxBound, analyze_boxed_system


def verify_assignment(test, assignment, n, rows, bounds):
    for coeffs, rhs in rows:
        total = sum(
            (coeffs[i] * assignment[i] for i in range(n)),
            Fraction(0),
        )
        test.assertEqual(total, rhs)
    for bound in bounds:
        value = assignment[bound.variable]
        if bound.direction == "lower":
            if bound.inclusive:
                test.assertGreaterEqual(value, bound.endpoint)
            else:
                test.assertGreater(value, bound.endpoint)
        else:
            if bound.inclusive:
                test.assertLessEqual(value, bound.endpoint)
            else:
                test.assertLess(value, bound.endpoint)


class BoxedSolverTests(unittest.TestCase):
    def test_bounded_vertex_path_returns_endpoint_witnesses(self):
        n = 2
        rows = [((Fraction(1), Fraction(1)), Fraction(10))]
        bounds = [
            BoxBound(0, Fraction(0), True, "lower"),
            BoxBound(0, Fraction(10), True, "upper"),
            BoxBound(1, Fraction(0), True, "lower"),
            BoxBound(1, Fraction(10), True, "upper"),
        ]

        analysis = analyze_boxed_system(n, rows, bounds)
        self.assertTrue(analysis.feasible)
        self.assertEqual(analysis.statuses[0], "multiple")
        self.assertEqual(analysis.statuses[1], "multiple")

        witness_x = analysis.witnesses[0]
        self.assertEqual(witness_x.first_value, Fraction(0))
        self.assertEqual(witness_x.second_value, Fraction(10))
        verify_assignment(self, witness_x.first_assignment, n, rows, bounds)
        verify_assignment(self, witness_x.second_assignment, n, rows, bounds)
        self.assertEqual(witness_x.first_assignment, {0: Fraction(0), 1: Fraction(10)})
        self.assertEqual(witness_x.second_assignment, {0: Fraction(10), 1: Fraction(0)})

    def test_contradictory_bounded_box_is_infeasible(self):
        n = 1
        rows = [((Fraction(1),), Fraction(1))]
        bounds = [
            BoxBound(0, Fraction(2), True, "lower"),
            BoxBound(0, Fraction(10), True, "upper"),
        ]
        analysis = analyze_boxed_system(n, rows, bounds)
        self.assertFalse(analysis.feasible)

    def test_strict_bound_path_produces_inside_witness(self):
        n = 1
        bounds = [
            BoxBound(0, Fraction(0), False, "lower"),  # 0 < x
            BoxBound(0, Fraction(1), True, "upper"),  # x <= 1
        ]
        analysis = analyze_boxed_system(n, [], bounds)
        self.assertTrue(analysis.feasible)
        self.assertEqual(analysis.statuses[0], "multiple")
        witness = analysis.witnesses[0]
        self.assertTrue(Fraction(0) < witness.first_value <= Fraction(1))
        self.assertTrue(Fraction(0) < witness.second_value <= Fraction(1))
        verify_assignment(self, witness.first_assignment, n, [], bounds)
        verify_assignment(self, witness.second_assignment, n, [], bounds)

    def test_cyclic_rational_rows_remain_unique_in_boxed_solver(self):
        n = 2
        rows = [
            ((Fraction(1), Fraction(-2)), Fraction(1)),
            ((Fraction(-3), Fraction(1)), Fraction(-5)),
        ]
        analysis = analyze_boxed_system(n, rows, [])
        self.assertTrue(analysis.feasible)
        self.assertEqual(analysis.statuses, {0: "unique", 1: "unique"})
        self.assertEqual(analysis.values[0], Fraction(9, 5))
        self.assertEqual(analysis.values[1], Fraction(2, 5))


if __name__ == "__main__":
    unittest.main()
