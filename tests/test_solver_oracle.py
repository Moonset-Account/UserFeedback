"""Exactness of the solver: cross-check against exhaustive enumeration."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_verify import analyze  # noqa: E402
from privacy_verify.solver import find_witness  # noqa: E402

from _util import brute_force_projection, brute_force_solutions, random_problem  # noqa: E402


class SolverOracleTests(unittest.TestCase):
    def test_random_small_instances_match_brute_force_projection(self):
        rng = random.Random(20261206)
        checked = 0
        for case in range(80):
            n = rng.randint(1, 4)
            width = rng.randint(1, 5)
            m = rng.randint(0, 5)
            problem = random_problem(rng, n=n, width=width, m=m)

            expected = brute_force_projection(problem)
            report = analyze(problem)
            got_values = {item.value for item in report.sensitive_values}

            self.assertEqual(
                got_values,
                set(expected),
                msg=(
                    f"case {case}: n={n} width={width} m={m} s={problem.sensitive}\n"
                    f"markers={[(m_.summary) for m_ in problem.markers]}\n"
                    f"expected projection={sorted(expected)} got={sorted(got_values)}"
                ),
            )
            # Every reported witness must be a genuine solution.
            for item in report.sensitive_values:
                self.assertIn(tuple(item.witness), brute_force_solutions(problem))
                self.assertEqual(item.witness[problem.sensitive], item.value)
            checked += 1
        self.assertGreaterEqual(checked, 80)

    def test_feasibility_matches_brute_force_on_harder_linear_systems(self):
        rng = random.Random(424242)
        from privacy_verify import IntervalMarker, TemplateProblem

        for case in range(60):
            n = rng.randint(2, 5)
            bounds = tuple((-3, 3) for _ in range(n))
            markers = []
            for _ in range(rng.randint(1, 6)):
                weights = tuple(rng.randint(-3, 3) for _ in range(n))
                lower = rng.randint(-12, 12)
                upper = lower + rng.randint(-2, 6)
                markers.append(IntervalMarker(weights, lower, upper))
            problem = TemplateProblem(
                n=n, bounds=bounds, markers=tuple(markers), sensitive=rng.randrange(n)
            )
            expected_feasible = bool(brute_force_solutions(problem))
            got_witness = find_witness(problem.all_rows(), problem.bounds)
            self.assertEqual(
                got_witness is not None,
                expected_feasible,
                msg=f"case {case}: markers={[m.summary for m in markers]}",
            )
            if got_witness is not None:
                self.assertIn(tuple(got_witness), brute_force_solutions(problem))

    def test_solver_returns_none_for_obvious_contradiction(self):
        from privacy_verify import IntervalMarker, TemplateProblem

        p = TemplateProblem(
            n=1,
            bounds=((0, 10),),
            markers=(
                IntervalMarker((1,), 0, 2),
                IntervalMarker((1,), 5, 7),
            ),
            sensitive=0,
        )
        self.assertIsNone(find_witness(p.all_rows(), p.bounds))

    def test_propagation_handles_single_value_domain(self):
        from privacy_verify import IntervalMarker, TemplateProblem

        p = TemplateProblem(
            n=2,
            bounds=((3, 3), (0, 100)),
            markers=(IntervalMarker((1, 1), 10, 11),),
            sensitive=1,
        )
        # x0=3 fixed by bounds; x0+x1 in [10,11) -> sum=10 -> x1=7
        report = analyze(p)
        self.assertEqual(report.status, "unique")
        self.assertEqual(report.sensitive_values[0].value, 7)
        self.assertEqual(report.sensitive_values[0].witness, (3, 7))


if __name__ == "__main__":
    unittest.main(verbosity=2)
