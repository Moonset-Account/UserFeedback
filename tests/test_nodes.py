"""节点层测试：终端单例、无效判断消去、相同子图合并、求值与可达集。"""

import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ordbdd.nodes import NodeFactory, evaluate  # noqa: E402


class NodeFactoryTest(unittest.TestCase):
    def setUp(self):
        self.factory = NodeFactory()

    def test_terminals_are_singletons_with_fixed_ids(self):
        self.assertTrue(self.factory.FALSE.is_terminal)
        self.assertTrue(self.factory.TRUE.is_terminal)
        self.assertFalse(self.factory.FALSE.value)
        self.assertTrue(self.factory.TRUE.value)
        self.assertEqual(self.factory.FALSE.node_id, 0)
        self.assertEqual(self.factory.TRUE.node_id, 1)

    def test_terminal_value_on_internal_raises(self):
        node = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        with self.assertRaises(ValueError):
            _ = node.value

    def test_redundant_test_elimination_returns_child(self):
        child = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        # low is high -> 无效判断，直接返回子节点，不新建节点。
        before = len(self.factory)
        eliminated = self.factory.make_node("b", child, child)
        self.assertIs(eliminated, child)
        self.assertEqual(len(self.factory), before)

    def test_identical_subgraphs_are_merged(self):
        n1 = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        n2 = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        self.assertIs(n1, n2)
        # 同变量不同子图不合并。
        n3 = self.factory.make_node("a", self.factory.TRUE, self.factory.FALSE)
        self.assertIsNot(n1, n3)

    def test_reachable_set_includes_terminals_and_dedupes_sharing(self):
        a = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        b1 = self.factory.make_node("b", self.factory.FALSE, a)
        b2 = self.factory.make_node("b", a, self.factory.TRUE)
        reach = self.factory.reachable([b1, b2])
        # b1, b2, a, FALSE, TRUE 共 5 个不同节点；a 只算一份。
        self.assertEqual(len(reach), 5)
        self.assertEqual(self.factory.node_count([b1, b2]), 5)

    def test_snapshot_detects_created_nodes(self):
        before = self.factory.snapshot()
        a = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        after = self.factory.snapshot()
        self.assertEqual(after - before, frozenset({a}))
        # 再取一次同构节点不产生新节点。
        again = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        self.assertIs(again, a)
        self.assertEqual(self.factory.snapshot(), after)

    def test_evaluate_with_dict_and_sequence_assignments(self):
        a = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        b = self.factory.make_node("b", self.factory.FALSE, a)
        variables = ("b", "a")
        truth = {}
        for bits in itertools.product((0, 1), repeat=2):
            assignment_seq = bits
            assignment_dict = dict(zip(variables, bits))
            got_seq = evaluate(b, assignment_seq, variables)
            got_dict = evaluate(b, assignment_dict, variables)
            expected = bool(bits[0] and bits[1])
            self.assertEqual(got_seq, expected)
            self.assertEqual(got_dict, expected)
            truth[bits] = got_dict
        self.assertEqual(truth, {(0, 0): False, (0, 1): False, (1, 0): False, (1, 1): True})

    def test_evaluate_rejects_missing_or_bad_values(self):
        a = self.factory.make_node("a", self.factory.FALSE, self.factory.TRUE)
        with self.assertRaises(KeyError):
            evaluate(a, {}, ("a",))
        with self.assertRaises(KeyError):
            evaluate(a, (), ("a",))
        with self.assertRaises(ValueError):
            evaluate(a, {"a": 2}, ("a",))

    def test_reachable_rejects_non_node_roots(self):
        with self.assertRaises(TypeError):
            self.factory.reachable([object()])
        with self.assertRaises(TypeError):
            self.factory.make_node("a", False, True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            self.factory.make_node(None, self.factory.FALSE, self.factory.TRUE)


if __name__ == "__main__":
    unittest.main()
