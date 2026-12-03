"""Tests for SQL three-valued logic and exact predicate evaluation."""

import unittest

from access_path_planner import Tri, eval3, parse_predicate
from access_path_planner.trivalue import tri_and, tri_not, tri_or


class TestThreeValuedTruthTables(unittest.TestCase):
    def test_not_table(self):
        self.assertIs(tri_not(Tri.TRUE), Tri.FALSE)
        self.assertIs(tri_not(Tri.FALSE), Tri.TRUE)
        self.assertIs(tri_not(Tri.UNKNOWN), Tri.UNKNOWN)

    def test_and_table(self):
        T, F, U = Tri.TRUE, Tri.FALSE, Tri.UNKNOWN
        self.assertIs(tri_and(T, T), T)
        self.assertIs(tri_and(T, F), F)
        self.assertIs(tri_and(F, T), F)
        self.assertIs(tri_and(F, F), F)
        self.assertIs(tri_and(T, U), U)
        self.assertIs(tri_and(U, T), U)
        self.assertIs(tri_and(F, U), F)
        self.assertIs(tri_and(U, F), F)
        self.assertIs(tri_and(U, U), U)

    def test_or_table(self):
        T, F, U = Tri.TRUE, Tri.FALSE, Tri.UNKNOWN
        self.assertIs(tri_or(T, T), T)
        self.assertIs(tri_or(T, F), T)
        self.assertIs(tri_or(F, T), T)
        self.assertIs(tri_or(F, F), F)
        self.assertIs(tri_or(T, U), T)
        self.assertIs(tri_or(U, T), T)
        self.assertIs(tri_or(F, U), U)
        self.assertIs(tri_or(U, F), U)
        self.assertIs(tri_or(U, U), U)


class TestEvalComparisonAndNull(unittest.TestCase):
    def test_comparison_with_null_is_unknown(self):
        expr = parse_predicate("x >= 0")
        self.assertIs(eval3(expr, {"x": None}, {}), Tri.UNKNOWN)
        self.assertIs(eval3(expr, {"x": 0}, {}), Tri.TRUE)
        self.assertIs(eval3(expr, {"x": -1}, {}), Tri.FALSE)

    def test_parameter_comparison(self):
        expr = parse_predicate("x = :p")
        self.assertIs(eval3(expr, {"x": 5}, {"p": 5}), Tri.TRUE)
        self.assertIs(eval3(expr, {"x": 5}, {"p": 6}), Tri.FALSE)
        self.assertIs(eval3(expr, {"x": None}, {"p": 5}), Tri.UNKNOWN)

    def test_is_null_and_is_not_null(self):
        isnull = parse_predicate("x IS NULL")
        isnotnull = parse_predicate("x IS NOT NULL")
        self.assertIs(eval3(isnull, {"x": None}, {}), Tri.TRUE)
        self.assertIs(eval3(isnull, {"x": 0}, {}), Tri.FALSE)
        self.assertIs(eval3(isnotnull, {"x": None}, {}), Tri.FALSE)
        self.assertIs(eval3(isnotnull, {"x": 0}, {}), Tri.TRUE)

    def test_null_or_equality_matches_null_row(self):
        # The canonical example query: NULL rows match via IS NULL.
        expr = parse_predicate("x IS NULL OR x = :p")
        self.assertIs(eval3(expr, {"x": None}, {"p": 0}), Tri.TRUE)
        self.assertIs(eval3(expr, {"x": 0}, {"p": 0}), Tri.TRUE)
        self.assertIs(eval3(expr, {"x": 7}, {"p": 7}), Tri.TRUE)
        self.assertIs(eval3(expr, {"x": 7}, {"p": 0}), Tri.FALSE)

    def test_not_unknown_stays_unknown(self):
        expr = parse_predicate("NOT (x = :p)")
        self.assertIs(eval3(expr, {"x": None}, {"p": 1}), Tri.UNKNOWN)
        self.assertIs(eval3(expr, {"x": 2}, {"p": 1}), Tri.TRUE)
        self.assertIs(eval3(expr, {"x": 1}, {"p": 1}), Tri.FALSE)

    def test_and_or_with_unknown(self):
        both = parse_predicate("x >= 0 AND x < 10")
        self.assertIs(eval3(both, {"x": None}, {}), Tri.UNKNOWN)
        self.assertIs(eval3(both, {"x": 5}, {}), Tri.TRUE)
        self.assertIs(eval3(both, {"x": 11}, {}), Tri.FALSE)

        or_expr = parse_predicate("x < 0 OR x IS NULL")
        self.assertIs(eval3(or_expr, {"x": None}, {}), Tri.TRUE)
        self.assertIs(eval3(or_expr, {"x": -2}, {}), Tri.TRUE)
        self.assertIs(eval3(or_expr, {"x": 3}, {}), Tri.FALSE)

    def test_check_unknown_is_legal_semantics(self):
        # A CHECK (x >= 0) yields UNKNOWN for NULL x; the row is legal.
        check = parse_predicate("x >= 0")
        for value in (None, 0, 5):
            truth = eval3(check, {"x": value}, {})
            self.assertIsNot(truth, Tri.FALSE, msg=f"x={value} must satisfy CHECK")
        self.assertIs(eval3(check, {"x": -1}, {}), Tri.FALSE)


if __name__ == "__main__":
    unittest.main()
