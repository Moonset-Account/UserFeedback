import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from elimplanner import Factor, FactorError, dense_factor, execute, plan
from support import reference_table

DOM = {"a": [0, 1], "b": [0, 1], "c": [0, 1]}


def factor(scope, entries):
    return Factor(tuple(scope), entries)


def dense(scope, entries):
    return dense_factor(scope, entries)


class SparseArithmeticTests(unittest.TestCase):
    def test_missing_entries_are_zero(self):
        f = factor(("a", "b"), {(0, 0): 2, (1, 1): 3})
        self.assertEqual(f.rows(), 2)
        report = execute(DOM, [f], ["a"], ["b"])
        self.assertEqual(report.final_entries, {(0,): 2, (1,): 3})
        self.assertEqual(report.final_rows, 2)

    def test_zero_becomes_missing_after_sum(self):
        f = factor(("a", "b"), {(0, 0): 4, (0, 1): -4, (1, 0): 1})
        report = execute(DOM, [f], ["a"], ["b"])
        self.assertEqual(report.final_entries, {(1,): 1})
        self.assertEqual(report.final_rows, 1)
        self.assertEqual(report.steps[0].result_rows, 1)

    def test_stored_zero_rejected(self):
        with self.assertRaises(FactorError):
            factor(("a",), {(0,): 0})

    def test_scalar_factor_kept_as_is(self):
        f = factor((), {(): -3})
        report = execute(DOM, [f], [], [])
        self.assertEqual(report.final_entries, {(): -3})
        self.assertEqual(report.steps, ())

    def test_scalar_zero_product_branch(self):
        # Two scalar factors cancel to nothing, so the query table is empty.
        f1 = factor((), {(): 2})
        f2 = factor((), {(): 3})
        f3 = factor(("a",), {(0,): 1})
        report = execute(DOM, [f1, f2, f3], ["a"], [])
        self.assertEqual(report.final_entries, {(0,): 6})


class QuerySemanticsTests(unittest.TestCase):
    def test_kept_variables_appear_in_result(self):
        f = factor(("a", "b", "c"), {(0, 0, 0): 1, (1, 1, 1): 2})
        report = execute(DOM, [f], ["a", "c"], ["b"])
        self.assertEqual(report.final_scope, ("a", "c"))
        self.assertEqual(report.final_entries, {(0, 0): 1, (1, 1): 2})

    def test_query_variable_absent_from_all_factors_is_materialised(self):
        # b never occurs: the query keeps b, so the table is replicated over b.
        f = factor(("a",), {(0,): 2, (1,): 5})
        report = execute(DOM, [f], ["a", "b"], [])
        self.assertEqual(report.final_scope, ("a", "b"))
        self.assertEqual(report.final_rows, 4)
        self.assertEqual(
            report.final_entries,
            {(0, 0): 2, (0, 1): 2, (1, 0): 5, (1, 1): 5},
        )

    def test_empty_query_yields_scalar(self):
        f = factor(("a", "b"), {(0, 0): 2, (0, 1): 3, (1, 1): -1})
        report = execute(DOM, [f], [], ["a", "b"])
        self.assertEqual(report.final_scope, ())
        self.assertEqual(report.final_entries, {(): 4})
        self.assertEqual(report.final_rows, 1)

    def test_all_variables_kept_means_no_steps(self):
        f1 = factor(("a", "b"), {(0, 0): 2, (1, 1): 3})
        f2 = factor(("b",), {(0,): 4, (1,): 4})
        report = execute(DOM, [f1, f2], ["a", "b"], [])
        self.assertEqual(report.order, ())
        self.assertEqual(report.steps, ())
        self.assertEqual(report.total_cost, 0)
        self.assertEqual(report.peak_rows, 0)
        self.assertEqual(report.final_entries, {(0, 0): 8, (1, 1): 12})

    def test_cancellation_can_empty_the_whole_answer(self):
        f1 = factor(("a", "b"), {(0, 0): 1, (0, 1): 1})
        f2 = factor(("b",), {(0,): 1, (1,): -1})
        report = execute(DOM, [f1, f2], ["a"], ["b"])
        self.assertEqual(report.final_entries, {})
        self.assertEqual(report.final_rows, 0)


class CrossCheckTests(unittest.TestCase):
    """Compare engine results with an independent dense enumeration."""

    def check(self, factors, keep):
        report = execute(DOM, factors, keep, [v for v in DOM if v not in keep])
        expected = reference_table(DOM, factors, keep)
        self.assertEqual(dict(report.final_entries), expected)
        self.assertEqual(report.final_scope, tuple(v for v in DOM if v in keep))

    def test_chain_negative(self):
        factors = [
            dense(("a", "b"), {(0, 0): 1, (0, 1): -2, (1, 0): 3, (1, 1): 4}),
            dense(("b", "c"), {(0, 0): -1, (0, 1): 2, (1, 0): 5, (1, 1): 1}),
        ]
        self.check(factors, ["a"])
        self.check(factors, ["c"])
        self.check(factors, [])

    def test_shared_variable_in_three_factors(self):
        factors = [
            dense(("a", "b"), {(0, 0): 2, (1, 0): -1, (1, 1): 3}),
            dense(("b", "c"), {(0, 1): 4, (1, 0): -2, (1, 1): 1}),
            dense(("a", "c"), {(0, 0): 1, (0, 1): 5, (1, 1): -4}),
        ]
        for keep in (["a"], ["b"], ["a", "b"]):
            self.check(factors, keep)

    def test_two_domains_of_different_size(self):
        dom = {"a": [0, 1], "b": [0, 1, 2]}
        factors = [
            Factor(("a", "b"), {(0, 0): 1, (0, 2): 2, (1, 1): -3, (1, 2): 4}),
            Factor(("b",), {(0,): 2, (2,): -1}),
        ]
        report = execute(dom, factors, ["a"], ["b"])
        expected = {}
        for a in dom["a"]:
            total = sum(
                factors[0].entries.get((a, b), 0) * factors[1].entries.get((b,), 0)
                for b in dom["b"]
            )
            expected[(a,)] = total
        self.assertEqual(dict(report.final_entries), {k: v for k, v in expected.items() if v != 0})


if __name__ == "__main__":
    unittest.main()
