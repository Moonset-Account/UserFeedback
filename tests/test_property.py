import random
import unittest
from fractions import Fraction

from config_preflight.boxed_solver import BoxBound, analyze_boxed_system


def dot(coeffs, values):
    return sum((c * v for c, v in zip(coeffs, values)), Fraction(0))


def random_boxed_system(seed):
    """Generate an equality + parameter-bound system with a known feasible point."""
    rng = random.Random(seed)
    n = rng.randint(1, 8)
    true_values = [Fraction(rng.randint(-5, 5)) for _ in range(n)]
    equality_rows = []

    for _ in range(rng.randint(0, n + 2)):
        coeffs = tuple(Fraction(rng.randint(-3, 3)) for _ in range(n))
        if any(coeff != 0 for coeff in coeffs):
            equality_rows.append((coeffs, dot(coeffs, true_values)))

    bounds = []
    for i in range(n):
        # The main randomized property exercises the bounded inclusive vertex
        # path.  Strict and one-sided cases are covered by focused tests.
        lower_gap = rng.randint(0, 3)
        upper_gap = rng.randint(0, 3)
        bounds.append(BoxBound(i, true_values[i] - lower_gap, True, "lower"))
        bounds.append(BoxBound(i, true_values[i] + upper_gap, True, "upper"))

    return n, true_values, equality_rows, bounds


def verify_boxed_assignment(test, assignment, n, equality_rows, bounds):
    for coeffs, rhs in equality_rows:
        test.assertEqual(
            dot(coeffs, [assignment[i] for i in range(n)]),
            rhs,
            "equality assignment mismatch",
        )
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


class RandomizedBoxedSolverPropertyTests(unittest.TestCase):
    def test_random_systems_have_valid_classifications_and_original_witnesses(self):
        for seed in range(160):
            with self.subTest(seed=seed):
                n, true_values, equality_rows, bounds = random_boxed_system(seed)

                true_assignment = {i: true_values[i] for i in range(n)}
                verify_boxed_assignment(self, true_assignment, n, equality_rows, bounds)

                analysis = analyze_boxed_system(n, equality_rows, bounds)
                self.assertTrue(analysis.feasible, f"seed {seed} unexpectedly infeasible")

                for i in range(n):
                    status = analysis.statuses[i]
                    if status == "unique":
                        self.assertEqual(
                            analysis.values[i],
                            true_values[i],
                            f"seed {seed}: unique parameter {i} differs from known feasible value",
                        )
                        self.assertIsNone(analysis.witnesses.get(i))
                    else:
                        self.assertEqual(status, "multiple")
                        witness = analysis.witnesses[i]
                        self.assertIsNotNone(witness)
                        self.assertEqual(witness.first_assignment[i], witness.first_value)
                        self.assertEqual(witness.second_assignment[i], witness.second_value)
                        self.assertNotEqual(
                            witness.first_assignment[i],
                            witness.second_assignment[i],
                        )
                        verify_boxed_assignment(
                            self,
                            witness.first_assignment,
                            n,
                            equality_rows,
                            bounds,
                        )
                        verify_boxed_assignment(
                            self,
                            witness.second_assignment,
                            n,
                            equality_rows,
                            bounds,
                        )


if __name__ == "__main__":
    unittest.main()
