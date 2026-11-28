import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dr_diag.model import Check, Result, make_problem


class ValidationTest(unittest.TestCase):
    def test_result_coerce_accepts_enum_and_strings(self):
        self.assertIs(Result.coerce("ok"), Result.OK)
        self.assertIs(Result.coerce("bad"), Result.BAD)
        self.assertIs(Result.coerce("unknown"), Result.UNKNOWN)
        self.assertIs(Result.coerce(Result.UNKNOWN), Result.UNKNOWN)

    def test_result_coerce_rejects_unknown_value(self):
        with self.assertRaises(ValueError):
            Result.coerce("normal")
        with self.assertRaises(TypeError):
            Result.coerce(123)

    def test_empty_scenarios_rejected(self):
        with self.assertRaises(ValueError):
            make_problem([], [Check("c1", 1)], {})

    def test_duplicate_scenario_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1", "s1"],
                [Check("c1", 1)],
                {"s1": {"c1": Result.OK}},
            )

    def test_duplicate_check_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1"],
                [Check("c1", 1), Check("c1", 2)],
                {"s1": {"c1": Result.OK}},
            )

    def test_negative_duration_rejected(self):
        with self.assertRaises(ValueError):
            Check("c1", -1)
        with self.assertRaises(TypeError):
            Check("c1", True)

    def test_missing_result_table_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1", "s2"],
                [Check("c1", 1)],
                {"s1": {"c1": Result.OK}},
            )

    def test_missing_check_result_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1"],
                [Check("c1", 1), Check("c2", 1)],
                {"s1": {"c1": Result.OK}},
            )

    def test_extra_check_result_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1"],
                [Check("c1", 1)],
                {"s1": {"c1": Result.OK, "c2": Result.BAD}},
            )

    def test_unknown_require_reference_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1"],
                [Check("c1", 1, requires=frozenset({"ghost"}))],
                {"s1": {"c1": Result.OK}},
            )

    def test_self_require_rejected(self):
        with self.assertRaises(ValueError):
            Check("c1", 1, requires=frozenset({"c1"}))

    def test_dependency_cycle_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1"],
                [
                    Check("a", 1, requires=frozenset({"b"})),
                    Check("b", 1, requires=frozenset({"a"})),
                ],
                {"s1": {"a": Result.OK, "b": Result.OK}},
            )

    def test_unknown_parallel_reference_rejected(self):
        with self.assertRaises(ValueError):
            make_problem(
                ["s1"],
                [Check("a", 1, parallel_with=frozenset({"ghost"}))],
                {"s1": {"a": Result.OK}},
            )

    def test_parallel_relation_is_symmetrized(self):
        problem = make_problem(
            ["s1"],
            [
                Check("a", 1, parallel_with=frozenset({"b"})),
                Check("b", 1),
            ],
            {"s1": {"a": Result.OK, "b": Result.OK}},
        )
        self.assertIn("b", problem.checks["a"].parallel_with)
        self.assertIn("a", problem.checks["b"].parallel_with)

    def test_string_results_are_coerced(self):
        problem = make_problem(
            ["s1", "s2"],
            [Check("c1", 1)],
            {"s1": {"c1": "ok"}, "s2": {"c1": "unknown"}},
        )
        self.assertIs(problem.result_of("s1", "c1"), Result.OK)
        self.assertIs(problem.result_of("s2", "c1"), Result.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
