import unittest
from fractions import Fraction

from config_preflight.solver import (
    INFEASIBLE,
    MULTIPLE,
    UNIQUE,
    LinearConstraint,
    analyze,
    find_assignment,
    is_feasible,
    project_parameter,
)


def equality(coeffs: tuple[Fraction, ...], rhs: Fraction) -> list[LinearConstraint]:
    return [
        LinearConstraint(coeffs, rhs, False),
        LinearConstraint(tuple(-c for c in coeffs), -rhs, False),
    ]


def verify_assignment(test: unittest.TestCase, assignment, constraints):
    for constraint in constraints:
        total = sum(
            (constraint.coeffs[i] * assignment[i] for i in range(len(constraint.coeffs))),
            Fraction(0),
        )
        if constraint.strict:
            test.assertLess(total, constraint.rhs, f"strict constraint violated: {constraint}")
        else:
            test.assertLessEqual(total, constraint.rhs, f"constraint violated: {constraint}")


class FourierMotzkinSolverTests(unittest.TestCase):
    def test_cyclic_rational_reference_has_unique_exact_solution(self):
        # a = 2b + 1; b = 3a - 5 -> b=2/5, a=9/5.
        constraints = []
        constraints += equality((Fraction(1), Fraction(-2)), Fraction(1))
        constraints += equality((Fraction(-3), Fraction(1)), Fraction(-5))

        self.assertTrue(is_feasible(constraints, 2))
        analysis = analyze(constraints, 2)
        self.assertTrue(analysis.feasible)
        self.assertEqual(analysis.statuses, {0: UNIQUE, 1: UNIQUE})
        self.assertEqual(analysis.values[0], Fraction(9, 5))
        self.assertEqual(analysis.values[1], Fraction(2, 5))
        assignment = find_assignment(constraints, 2)
        verify_assignment(self, assignment, constraints)
        self.assertEqual(assignment, {0: Fraction(9, 5), 1: Fraction(2, 5)})

    def test_mutually_cyclic_equations_are_infeasible(self):
        # x = y + 1 and y = x + 1 imply 0 = 2.
        constraints = []
        constraints += equality((Fraction(1), Fraction(-1)), Fraction(1))
        constraints += equality((Fraction(-1), Fraction(1)), Fraction(1))
        analysis = analyze(constraints, 2)
        self.assertFalse(analysis.feasible)

    def test_underdetermined_bounded_system_has_two_distinct_witnesses(self):
        constraints = equality((Fraction(1), Fraction(1)), Fraction(10))
        # 0 <= x <= 10 and 0 <= y <= 10.
        constraints.append(LinearConstraint((Fraction(-1), Fraction(0)), Fraction(0)))
        constraints.append(LinearConstraint((Fraction(1), Fraction(0)), Fraction(10)))
        constraints.append(LinearConstraint((Fraction(0), Fraction(-1)), Fraction(0)))
        constraints.append(LinearConstraint((Fraction(0), Fraction(1)), Fraction(10)))

        analysis = analyze(constraints, 2)
        self.assertTrue(analysis.feasible)
        self.assertEqual(analysis.statuses[0], MULTIPLE)
        self.assertEqual(analysis.statuses[1], MULTIPLE)

        witness = analysis.witnesses[0]
        self.assertNotEqual(witness.first_assignment[0], witness.second_assignment[0])
        self.assertEqual(witness.first_assignment[0], witness.first_value)
        self.assertEqual(witness.second_assignment[0], witness.second_value)
        verify_assignment(self, witness.first_assignment, constraints)
        verify_assignment(self, witness.second_assignment, constraints)
        self.assertNotEqual(
            witness.first_assignment, witness.second_assignment
        )

    def test_bounds_can_pin_an_equality_nullspace_to_one_point(self):
        constraints = equality((Fraction(1), Fraction(1)), Fraction(1))
        # x == 0 through a zero-width inclusive interval.
        constraints.append(LinearConstraint((Fraction(-1), Fraction(0)), Fraction(0)))
        constraints.append(LinearConstraint((Fraction(1), Fraction(0)), Fraction(0)))

        projection = project_parameter(constraints, 2, 0)
        self.assertIsNotNone(projection)
        self.assertTrue(projection.is_unique)
        self.assertEqual(projection.unique_value, Fraction(0))

        analysis = analyze(constraints, 2)
        self.assertEqual(analysis.statuses, {0: UNIQUE, 1: UNIQUE})
        self.assertEqual(analysis.values[1], Fraction(1))
        self.assertEqual(analysis.witnesses, {})

    def test_strict_interval_witness_stays_inside_open_bounds(self):
        # 0 < x < 1.
        constraints = [
            LinearConstraint((Fraction(-1),), Fraction(0), strict=True),
            LinearConstraint((Fraction(1),), Fraction(1), strict=True),
        ]
        analysis = analyze(constraints, 1)
        self.assertEqual(analysis.statuses[0], MULTIPLE)
        witness = analysis.witnesses[0]
        self.assertTrue(Fraction(0) < witness.first_value < Fraction(1))
        self.assertTrue(Fraction(0) < witness.second_value < Fraction(1))
        verify_assignment(self, witness.first_assignment, constraints)
        verify_assignment(self, witness.second_assignment, constraints)

    def test_fixed_assignment_respects_rational_value(self):
        constraints = equality((Fraction(1), Fraction(1)), Fraction(10))
        assignment = find_assignment(constraints, 2, {0: Fraction(7, 3)})
        self.assertEqual(assignment[0], Fraction(7, 3))
        self.assertEqual(assignment[1], Fraction(23, 3))
        verify_assignment(self, assignment, constraints)


if __name__ == "__main__":
    unittest.main()
