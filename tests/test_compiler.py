"""编译器测试：解析、布尔算子、归约、多根共享与全赋值核对。"""

import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ordbdd import BDD, NodeFactory, parse_expression, equivalent  # noqa: E402


def ast_truth(ast, env):
    """AST 的朴素真值表参考实现。"""
    if isinstance(ast, str):
        return bool(env[ast])
    head = ast[0]
    if head == "const":
        return bool(ast[1])
    if head == "!":
        return not ast_truth(ast[1], env)
    left, right = ast_truth(ast[1], env), ast_truth(ast[2], env)
    if head == "&":
        return left and right
    if head == "|":
        return left or right
    if head == "->":
        return (not left) or right
    if head == "<->":
        return left == right
    raise AssertionError(head)


EXPRESSIONS = [
    "a",
    "!a",
    "a & b",
    "a | b",
    "a -> b",
    "a <-> b",
    "!(a & b) <-> (!a | !b)",          # 德摩根
    "a -> (b -> c)",
    "(a | b) & (!a | c)",
    "a & !a",                            # 常量 FALSE，归约到终端
    "a | !a",                            # 常量 TRUE
    "a & b & c | !a & (b <-> c)",
    "(a -> b) & (b -> c) -> (a -> c)",  # 恒真
]


class ParserTest(unittest.TestCase):
    def test_parse_structures(self):
        self.assertEqual(parse_expression("a"), "a")
        self.assertEqual(parse_expression("!a"), ("!", "a"))
        self.assertEqual(parse_expression("a & b"), ("&", "a", "b"))
        self.assertEqual(parse_expression("a -> b <-> c"),
                         ("<->", ("->", "a", "b"), "c"))
        # & 优先级高于 |，! 最高。
        self.assertEqual(parse_expression("!a | b & c"),
                         ("|", ("!", "a"), ("&", "b", "c")))
        # 括号改变结合。
        self.assertEqual(parse_expression("(a | b) & c"),
                         ("&", ("|", "a", "b"), "c"))
        # -> 右结合。
        self.assertEqual(parse_expression("a -> b -> c"),
                         ("->", "a", ("->", "b", "c")))

    def test_parse_constants(self):
        self.assertEqual(parse_expression("0"), ("const", False))
        self.assertEqual(parse_expression("1"), ("const", True))
        self.assertEqual(parse_expression("true & false"),
                         ("&", ("const", True), ("const", False)))

    def test_parse_errors(self):
        for bad in ("", "   ", "a &", "(a & b", "a b", "a @ b", "!"):
            with self.assertRaises(ValueError):
                parse_expression(bad)


class CompilationTest(unittest.TestCase):
    def setUp(self):
        self.factory = NodeFactory()
        self.bdd = BDD(("a", "b", "c"), factory=self.factory)

    def test_all_expressions_match_truth_tables(self):
        for text in EXPRESSIONS:
            ast = parse_expression(text)
            root = self.bdd.compile_ast(ast)
            for bits in itertools.product((0, 1), repeat=3):
                env = dict(zip(("a", "b", "c"), bits))
                self.assertEqual(
                    self.bdd.evaluate(root, env),
                    ast_truth(ast, env),
                    msg=f"{text} 在 {env} 下不一致",
                )

    def test_constant_rules_reduce_to_terminals(self):
        self.assertIs(self.bdd.compile_text("a & !a"), self.factory.FALSE)
        self.assertIs(self.bdd.compile_text("a | !a"), self.factory.TRUE)
        self.assertIs(self.bdd.compile_text("a -> a"), self.factory.TRUE)
        self.assertIs(self.bdd.compile_text("a <-> a"), self.factory.TRUE)

    def test_apply_ops_and_negate(self):
        a = self.bdd.variable_node("a")
        b = self.bdd.variable_node("b")
        cases = {
            "&": lambda x, y: x and y,
            "|": lambda x, y: x or y,
            "->": lambda x, y: (not x) or y,
            "<->": lambda x, y: x == y,
        }
        for op, fn in cases.items():
            root = self.bdd.apply(op, a, b)
            for x, y in itertools.product((0, 1), repeat=2):
                self.assertEqual(
                    self.bdd.evaluate(root, {"a": x, "b": y, "c": 0}),
                    fn(bool(x), bool(y)),
                )
        self.assertIs(self.bdd.negate(self.factory.TRUE), self.factory.FALSE)
        # 双重否定回到原根。
        self.assertIs(self.bdd.negate(self.bdd.negate(a)), a)

    def test_multiple_roots_share_common_subgraph(self):
        r1 = self.bdd.add_rule("r1", "a & b")
        self.bdd.add_rule("r2", "a & b | c")
        r3 = self.bdd.add_rule("r3", parse_expression("a & b"))
        # r1 与 r3 是同一规则，根必须是同一个节点对象（相同子图合并）。
        self.assertIs(r1, r3)
        # 不同构造路径得到的 !(a&b) 也必须 intern 成同一对象，
        # 且其内部子节点与 r1 的子节点公用。
        r4 = self.bdd.add_rule("r4", "!(a & b)")
        self.assertIs(r4, self.bdd.negate(r1))
        self.assertIs(r4.low, self.factory.TRUE)
        self.assertIs(r4.high.high, self.factory.FALSE)
        # 多根合计节点数严格小于各根单独计数之和，证明共享被去重。
        roots = list(self.bdd.roots.values())
        shared_count = self.factory.node_count(roots)
        separate_sum = sum(self.factory.node_count([root]) for root in roots)
        self.assertLess(shared_count, separate_sum)

    def test_unknown_variable_and_bad_ast_rejected(self):
        with self.assertRaises(KeyError):
            self.bdd.variable_node("z")
        with self.assertRaises(ValueError):
            self.bdd.compile_ast(("?", "a"))
        with self.assertRaises(ValueError):
            self.bdd.add_rule("", "a")

    def test_bdd_constructor_validates_variables(self):
        with self.assertRaises(ValueError):
            BDD(())
        with self.assertRaises(ValueError):
            BDD(("a", "a"))
        with self.assertRaises(ValueError):
            BDD(tuple("abcdefgh"))  # 八个变量，超出七变量限制

    def test_equivalent_helper_on_identical_bdd(self):
        self.bdd.add_rule("r1", "a & b | c")
        self.assertTrue(equivalent(self.bdd, self.bdd))


if __name__ == "__main__":
    unittest.main()
