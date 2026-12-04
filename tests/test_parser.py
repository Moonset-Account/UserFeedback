"""Parser tests: nesting, calls, addition, precedence, error reporting."""

import unittest

from desensitizer import ast
from desensitizer.parser import ParseError, parse


class TestParser(unittest.TestCase):
    def test_addition_is_left_associative(self):
        tree = parse("1 + 2 + 3")
        self.assertIsInstance(tree, ast.Add)
        self.assertIsInstance(tree.left, ast.Add)
        self.assertIsInstance(tree.right, ast.Number)
        self.assertEqual(tree.right.value, "3")

    def test_parenthesized_addition_used_as_call_argument(self):
        tree = parse("f(1 + 2)")
        self.assertIsInstance(tree, ast.Call)
        self.assertIsInstance(tree.arg, ast.Add)
        self.assertEqual(tree.callee.name, "f")

    def test_nested_let_and_fun(self):
        tree = parse("let a = 1 in fun p -> a + p")
        self.assertIsInstance(tree, ast.Let)
        self.assertEqual(tree.name, "a")
        self.assertIsInstance(tree.body, ast.Fun)
        self.assertEqual(tree.body.param, "p")

    def test_call_of_parenthesized_function(self):
        tree = parse("(fun x -> x)(7)")
        self.assertIsInstance(tree, ast.Call)
        self.assertIsInstance(tree.callee, ast.Fun)
        self.assertEqual(tree.arg.value, "7")

    def test_string_literal_node_keeps_raw(self):
        tree = parse('"a\\"b"')
        self.assertIsInstance(tree, ast.String)
        self.assertEqual(tree.raw, 'a"b')

    def test_trailing_tokens_rejected(self):
        with self.assertRaises(ParseError):
            parse("1 2")

    def test_missing_arrow_rejected(self):
        with self.assertRaises(ParseError):
            parse("fun x x")

    def test_missing_in_rejected(self):
        with self.assertRaises(ParseError):
            parse("let x = 1 x")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
