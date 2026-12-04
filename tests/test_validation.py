import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from elimplanner import (
    Factor,
    FactorError,
    InfeasibleBudget,
    dense_factor,
    describe,
    execute,
    plan,
)

DOM = {"a": [0, 1], "b": [0, 1], "c": [0, 1]}


class FactorValidationTests(unittest.TestCase):
    def test_dense_factor_drops_zeros(self):
        f = dense_factor(["a", "b"], {(0, 0): 0, (0, 1): 2, (1, 1): 0})
        self.assertEqual(f.scope, ("a", "b"))
        self.assertEqual(f.entries, {(0, 1): 2})

    def test_zero_after_scope_conversion_rejected(self):
        with self.assertRaises(FactorError):
            Factor(("a",), {(0,): 0})

    def test_wrong_key_length(self):
        with self.assertRaises(FactorError):
            Factor(("a",), {(0, 1): 3})

    def test_non_numeric_value(self):
        for bad in ("2", None, [1], True):
            with self.assertRaises(FactorError):
                Factor(("a",), {(0,): bad})

    def test_nan_and_infinity_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(FactorError):
                Factor(("a",), {(0,): bad})

    def test_duplicate_variable_in_scope(self):
        with self.assertRaises(FactorError):
            Factor(("a", "a"), {(0, 0): 1})

    def test_scalar_with_two_entries_rejected(self):
        with self.assertRaises(FactorError):
            Factor((), {(): 1, ("x",): 2})

    def test_scope_reordered_to_domain_order(self):
        f = Factor(("b", "a"), {(1, 0): 5, (0, 1): 7})
        report = execute(DOM, [f], ["a", "b"], [])
        self.assertEqual(report.final_scope, ("a", "b"))
        # (b=1, a=0) becomes (a=0, b=1) and (b=0, a=1) becomes (a=1, b=0).
        self.assertEqual(dict(report.final_entries), {(0, 1): 5, (1, 0): 7})

    def test_fraction_values_are_exact(self):
        f = Factor(("a", "b"), {(0, 0): Fraction(1, 3), (0, 1): Fraction(-1, 3)})
        report = execute(DOM, [f], ["a"], ["b"])
        self.assertEqual(report.final_entries, {})


class InputValidationTests(unittest.TestCase):
    def test_unknown_variable_in_factor(self):
        with self.assertRaises(FactorError):
            execute(DOM, [Factor(("a", "z"), {(0, 0): 1})], ["a"], [])

    def test_value_outside_domain(self):
        with self.assertRaises(FactorError):
            execute(DOM, [Factor(("a",), {(9,): 1})], ["a"], [])

    def test_duplicate_labels(self):
        fs = [Factor(("a",), {(0,): 1})]
        with self.assertRaises(FactorError):
            execute(DOM, {1: fs[0]}, ["a"], [])
        with self.assertRaises(FactorError):
            execute(DOM, [("x", fs[0]), ("x", fs[0])], ["a"], [])

    def test_non_factor_in_collection(self):
        with self.assertRaises(FactorError):
            execute(DOM, [("x", 5)], ["a"], [])

    def test_empty_domain_rejected(self):
        for dom in ({}, {"a": []}, {"a": [0, 0]}, {"a": "01"}):
            with self.assertRaises(FactorError):
                plan(dom, {"f": Factor(("a",), {(0,): 1})}, [])

    def test_query_validation(self):
        fs = {"f": Factor(("a",), {(0,): 1})}
        with self.assertRaises(FactorError):
            execute(DOM, fs, ["a", "a"], [])
        with self.assertRaises(FactorError):
            execute(DOM, fs, ["z"], [])
        with self.assertRaises(FactorError):
            execute(DOM, fs, "a", [])

    def test_order_must_cover_exactly_eliminable_variables(self):
        fs = {"f": Factor(("a", "b"), {(0, 0): 1})}
        with self.assertRaises(FactorError):
            execute(DOM, fs, ["a"], [])          # missing b
        with self.assertRaises(FactorError):
            execute(DOM, fs, ["a"], ["c"])       # not eliminable
        with self.assertRaises(FactorError):
            execute(DOM, fs, ["a"], ["b", "b"])  # duplicate

    def test_no_factors_rejected(self):
        with self.assertRaises(FactorError):
            execute(DOM, {}, ["a"], [])

    def test_sequence_of_factors_is_accepted(self):
        fs = [Factor(("a", "b"), {(0, 0): 2, (1, 1): 3}), Factor(("b",), {(0,): 5})]
        rep = execute(DOM, fs, ["a"], ["b"])
        self.assertEqual(dict(rep.final_entries), {(0,): 10})
        p = plan(DOM, fs, ["a"])
        self.assertEqual(dict(p.final_entries), {(0,): 10})

    def test_plan_query_variable_only_eliminable_check(self):
        # c is in the domain but in no factor; it is not eliminable and does
        # not need to appear in the order.
        fs = {"f": Factor(("a",), {(0,): 2})}
        self.assertEqual(plan(DOM, fs, ["a"]).order, ())

    def test_budget_must_be_integer(self):
        fs = {"f": Factor(("a",), {(0,): 2})}
        with self.assertRaises(FactorError):
            plan(DOM, fs, ["a"], peak_budget=-1)


class DescribeTests(unittest.TestCase):
    def test_describe_lists_steps_and_values(self):
        fs = {
            "ab": Factor(("a", "b"), {(0, 0): 2, (1, 1): 3}),
            "bc": Factor(("b", "c"), {(0, 0): 5, (1, 1): 7}),
        }
        rep = execute(DOM, fs, ["a"], ["c", "b"])
        text = describe(rep)
        self.assertIn("order: c, b", text)
        self.assertIn("eliminate c", text)
        self.assertIn("eliminate b", text)
        self.assertIn("total product-stream combinations: 4", text)
        self.assertIn("peak memory rows: 7", text)
        self.assertIn("(0,) -> 10", text)
        self.assertIn("(1,) -> 21", text)

    def test_describe_with_no_steps(self):
        fs = {"f": Factor(("a",), {(0,): 1})}
        text = describe(plan(DOM, fs, ["a"]))
        self.assertIn("order: (none)", text)


if __name__ == "__main__":
    unittest.main()
