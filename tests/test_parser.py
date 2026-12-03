"""Tests for the predicate parser and SQL-like rendering."""

import unittest

from access_path_planner import (
    And,
    ColumnRef,
    Compare,
    IsNull,
    Literal,
    Not,
    Or,
    ParamRef,
    ParseError,
    parse_predicate,
    render,
)


class TestParserStructure(unittest.TestCase):
    def test_simple_comparison(self):
        node = parse_predicate("x >= 0")
        self.assertIsInstance(node, Compare)
        self.assertEqual(node.op, ">=")
        self.assertIsInstance(node.left, ColumnRef)
        self.assertEqual(node.left.name, "x")
        self.assertEqual(node.right, Literal(0))

    def test_all_operators(self):
        for op, text in [
            ("=", "a = 1"),
            ("!=", "a != 1"),
            ("!=", "a <> 1"),
            ("<", "a < 1"),
            ("<=", "a <= 1"),
            (">", "a > 1"),
            (">=", "a >= 1"),
        ]:
            node = parse_predicate(text)
            self.assertIsInstance(node, Compare, msg=text)
            self.assertEqual(node.op, op, msg=text)

    def test_is_null_forms(self):
        node = parse_predicate("x IS NULL")
        self.assertIsInstance(node, IsNull)
        self.assertFalse(node.negated)
        self.assertEqual(node.operand, ColumnRef("x"))

        node = parse_predicate("x IS NOT NULL")
        self.assertIsInstance(node, IsNull)
        self.assertTrue(node.negated)

    def test_parameter(self):
        node = parse_predicate("x = :p")
        self.assertEqual(node.right, ParamRef("p"))

    def test_negative_literal(self):
        node = parse_predicate("x > -1")
        self.assertEqual(node.right, Literal(-1))
        node2 = parse_predicate("-1 <= x")
        self.assertEqual(node2.left, Literal(-1))

    def test_precedence_or_vs_and(self):
        node = parse_predicate("a = 1 OR b = 2 AND c = 3")
        self.assertIsInstance(node, Or)
        self.assertIsInstance(node.left, Compare)
        self.assertIsInstance(node.right, And)
        self.assertIsInstance(node.right.left, Compare)
        self.assertIsInstance(node.right.right, Compare)

    def test_and_binds_tighter_than_or_with_parens(self):
        node = parse_predicate("(a = 1 OR b = 2) AND c = 3")
        self.assertIsInstance(node, And)
        self.assertIsInstance(node.left, Or)
        self.assertIsInstance(node.right, Compare)

    def test_not_precedence(self):
        node = parse_predicate("NOT x = 1")
        self.assertIsInstance(node, Not)
        self.assertIsInstance(node.operand, Compare)

    def test_not_chain_and_parenthesized(self):
        node = parse_predicate("NOT (x IS NULL OR y = :q)")
        self.assertIsInstance(node, Not)
        self.assertIsInstance(node.operand, Or)
        self.assertIsInstance(node.operand.left, IsNull)
        self.assertIsInstance(node.operand.right, Compare)
        self.assertEqual(node.operand.right.right, ParamRef("q"))

    def test_keywords_case_insensitive_and_whitespace(self):
        node = parse_predicate("  X Is Not Null\tAnd\tY>=:P ")
        self.assertIsInstance(node, And)
        self.assertIsInstance(node.left, IsNull)
        self.assertTrue(node.left.negated)
        self.assertIsInstance(node.right, Compare)
        self.assertEqual(node.right.right, ParamRef("P"))


class TestParserErrors(unittest.TestCase):
    def test_empty(self):
        with self.assertRaises(ParseError):
            parse_predicate("")
        with self.assertRaises(ParseError):
            parse_predicate("   ")

    def test_garbage(self):
        with self.assertRaises(ParseError):
            parse_predicate("x + 1")  # arithmetic is not part of the language

    def test_trailing_tokens(self):
        with self.assertRaises(ParseError):
            parse_predicate("x = 1 y = 2")

    def test_unclosed_paren(self):
        with self.assertRaises(ParseError):
            parse_predicate("(x = 1")

    def test_bare_column_is_not_predicate(self):
        with self.assertRaises(ParseError):
            parse_predicate("x")

    def test_bad_character(self):
        with self.assertRaises(ParseError):
            parse_predicate("x = @1")


class TestRenderRoundTrip(unittest.TestCase):
    def test_render_contains_key_parts(self):
        node = parse_predicate("x IS NULL OR x = :p")
        text = render(node)
        self.assertIn("x IS NULL", text)
        self.assertIn("x = :p", text)

    def test_render_reparses_to_equivalent_shape(self):
        original = "NOT (x >= 0 AND y IS NOT NULL)"
        node = parse_predicate(original)
        reparsed = parse_predicate(render(node))
        self.assertEqual(render(reparsed), render(node))


if __name__ == "__main__":
    unittest.main()
