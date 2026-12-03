"""Node/Graph 数据模型与图结构校验测试。"""

import unittest

from batch_planner import Graph, GraphValidationError, Node


class TestNodeValidation(unittest.TestCase):
    def test_valid_node_normalises_parents_to_tuple(self):
        node = Node("a", size=2, exec_cost=1.5, write_cost=0, read_cost=3,
                    parents=["p1", "p2"])
        self.assertEqual(node.parents, ("p1", "p2"))
        self.assertEqual(node.size, 2.0)

    def test_name_must_be_nonempty_string(self):
        with self.assertRaises(ValueError):
            Node("", size=1, exec_cost=0, write_cost=0, read_cost=0)

    def test_size_must_be_positive(self):
        with self.assertRaises(ValueError):
            Node("a", size=0, exec_cost=0, write_cost=0, read_cost=0)
        with self.assertRaises(ValueError):
            Node("a", size=-1, exec_cost=0, write_cost=0, read_cost=0)

    def test_costs_must_be_nonnegative_reals(self):
        for field in ("exec_cost", "write_cost", "read_cost"):
            kwargs = {"exec_cost": 0, "write_cost": 0, "read_cost": 0}
            kwargs[field] = -0.1
            with self.assertRaises(ValueError):
                Node("a", size=1, **kwargs)
        with self.assertRaises(TypeError):
            Node("a", size=1, exec_cost="1", write_cost=0, read_cost=0)

    def test_bool_is_not_accepted_as_number(self):
        with self.assertRaises(TypeError):
            Node("a", size=True, exec_cost=0, write_cost=0, read_cost=0)

    def test_duplicate_parents_rejected(self):
        with self.assertRaises(ValueError):
            Node("a", size=1, exec_cost=0, write_cost=0, read_cost=0,
                 parents=("x", "x"))

    def test_node_is_frozen(self):
        node = Node("a", size=1, exec_cost=0, write_cost=0, read_cost=0)
        with self.assertRaises(Exception):
            node.size = 5  # type: ignore[misc]


class TestGraphValidation(unittest.TestCase):
    def test_duplicate_node_name(self):
        nodes = [
            Node("a", 1, 0, 0, 0),
            Node("a", 2, 0, 0, 0),
        ]
        with self.assertRaises(GraphValidationError):
            Graph(nodes)

    def test_unknown_parent(self):
        with self.assertRaises(GraphValidationError):
            Graph([Node("a", 1, 0, 0, 0, parents=("ghost",))])

    def test_self_loop_rejected(self):
        with self.assertRaises(GraphValidationError):
            Graph([Node("a", 1, 0, 0, 0, parents=("a",))])

    def test_two_node_cycle_rejected(self):
        nodes = [
            Node("a", 1, 0, 0, 0, parents=("b",)),
            Node("b", 1, 0, 0, 0, parents=("a",)),
        ]
        with self.assertRaises(GraphValidationError):
            Graph(nodes)

    def test_topological_order_respects_edges(self):
        nodes = [
            Node("d", 1, 0, 0, 0, parents=("b", "c")),
            Node("b", 1, 0, 0, 0, parents=("a",)),
            Node("c", 1, 0, 0, 0, parents=("a",)),
            Node("a", 1, 0, 0, 0),
        ]
        graph = Graph(nodes)
        order = graph.topological_order
        self.assertLess(order.index("a"), order.index("b"))
        self.assertLess(order.index("a"), order.index("c"))
        self.assertLess(order.index("b"), order.index("d"))
        self.assertLess(order.index("c"), order.index("d"))
        self.assertEqual(len(order), 4)

    def test_ancestors_closure(self):
        graph = Graph([
            Node("a", 1, 0, 0, 0),
            Node("b", 1, 0, 0, 0, parents=("a",)),
            Node("c", 1, 0, 0, 0, parents=("b",)),
            Node("lonely", 1, 0, 0, 0),
        ])
        self.assertEqual(graph.ancestors_of(("c",)), frozenset({"a", "b", "c"}))


if __name__ == "__main__":
    unittest.main()
