"""模型层测试：节点构造、输入校验、DAG 收集、环检测。

全部数据均为本地合成的小表达式，不接触任何真实账户、设备或外部系统。
"""

import unittest
from fractions import Fraction

from boolean_acceptance import (
    AND,
    NOT,
    OR,
    Gate,
    Leaf,
    NotNode,
    collect_nodes,
    collect_variables,
    gate_count,
    leaf_count,
)


class ModelValidationTest(unittest.TestCase):
    def test_leaf_requires_nonempty_name(self):
        with self.assertRaises(ValueError):
            Leaf("", 1)

    def test_leaf_rejects_negative_cost(self):
        with self.assertRaises(ValueError):
            Leaf("x", -1)

    def test_leaf_rejects_non_integer_cost(self):
        for bad in (1.5, "2", None):
            with self.subTest(bad=bad):
                with self.assertRaises(TypeError):
                    Leaf("x", bad)

    def test_leaf_rejects_bool_cost(self):
        with self.assertRaises(TypeError):
            Leaf("x", True)

    def test_gate_probability_bounds(self):
        x = Leaf("x", 1)
        with self.assertRaises(ValueError):
            AND(x, x, Fraction(-1, 2))
        with self.assertRaises(ValueError):
            AND(x, x, Fraction(3, 2))

    def test_gate_probability_accepts_boundaries_and_strings(self):
        x = Leaf("x", 1)
        self.assertEqual(AND(x, x, 0).left_first_prob, Fraction(0))
        self.assertEqual(AND(x, x, 1).left_first_prob, Fraction(1))
        self.assertEqual(AND(x, x, "1/4").left_first_prob, Fraction(1, 4))

    def test_gate_probability_rejects_bool(self):
        x = Leaf("x", 1)
        with self.assertRaises(TypeError):
            AND(x, x, True)

    def test_gate_rejects_unknown_op_and_bad_children(self):
        x = Leaf("x", 1)
        with self.assertRaises(ValueError):
            Gate(op="xor", left=x, right=x)
        with self.assertRaises(TypeError):
            AND(x, True)
        with self.assertRaises(TypeError):
            NOT(True)

    def test_nodes_are_frozen_and_have_distinct_uids(self):
        a = Leaf("x", 1)
        b = Leaf("x", 1)
        self.assertNotEqual(a.uid, b.uid)
        with self.assertRaises(Exception):
            a.cost = 5  # type: ignore[misc]


class DagCollectionTest(unittest.TestCase):
    def test_shared_subexpression_is_deduplicated(self):
        shared = Leaf("x", 2)
        root = AND(shared, OR(shared, Leaf("y", 3)))
        nodes = collect_nodes(root)
        uids = [node.uid for node in nodes]
        self.assertEqual(len(uids), len(set(uids)))
        self.assertEqual(leaf_count(root), 2)
        self.assertEqual(gate_count(root), 2)
        self.assertEqual(collect_variables(root), frozenset({"x", "y"}))
        self.assertIs(nodes[0], root)

    def test_not_node_collection(self):
        x = Leaf("x", 1)
        root = NOT(AND(x, NOT(x)))
        nodes = collect_nodes(root)
        self.assertEqual(sum(isinstance(n, NotNode) for n in nodes), 2)
        self.assertEqual(leaf_count(root), 1)

    def test_cycle_is_rejected(self):
        x = Leaf("x", 1)
        gate_a = AND(x, x)
        # frozen 节点无法直接改字段，用 __new__ 绕过构造校验制造一个合成环，
        # 仅用于验证 collect_nodes 的防御性判断。
        cyclic = Gate.__new__(Gate)
        object.__setattr__(cyclic, "op", "and")
        object.__setattr__(cyclic, "left", gate_a)
        object.__setattr__(cyclic, "right", cyclic)
        object.__setattr__(cyclic, "left_first_prob", Fraction(1, 2))
        object.__setattr__(cyclic, "uid", 10_000_000)
        with self.assertRaises(ValueError):
            collect_nodes(cyclic)

    def test_collect_rejects_non_node_root(self):
        with self.assertRaises(TypeError):
            collect_nodes(True)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
