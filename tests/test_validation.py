"""构图/取值/反传阶段的边界与错误处理测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import Graph, MiniADError


class ValidationTest(unittest.TestCase):
    def test_missing_feed(self):
        g = Graph()
        x = g.input("x", (2,))
        z = g.sum(x)
        with self.assertRaises(MiniADError):
            g.forward(z, {})

    def test_shape_mismatch_feed(self):
        g = Graph()
        x = g.input("x", (2, 3))
        z = g.sum(x)
        with self.assertRaises(MiniADError):
            g.forward(z, {"x": [1, 2, 3]})

    def test_duplicate_input_name(self):
        g = Graph()
        g.input("x", (2,))
        with self.assertRaises(MiniADError):
            g.input("x", (3,))

    def test_unknown_node_id(self):
        g = Graph()
        with self.assertRaises(MiniADError):
            g.add(0, 1)

    def test_bad_broadcast_shape(self):
        g = Graph()
        x = g.input("x", (3,))
        y = g.input("y", (4,))
        z = g.sum(g.add(x, y))
        with self.assertRaises(MiniADError):
            g.forward(z, {"x": [1, 2, 3], "y": [1, 2, 3, 4]})

    def test_axis_out_of_range(self):
        g = Graph()
        x = g.input("x", (2, 3))
        z = g.sum(x, axis=2)
        with self.assertRaises(MiniADError):
            g.forward(z, {"x": [[1, 2, 3], [4, 5, 6]]})

    def test_gather_index_out_of_range_raises_index_error(self):
        g = Graph()
        w = g.input("w", (3,))
        idx = g.constant([0, 9])
        z = g.sum(g.gather(w, idx, axis=0))
        with self.assertRaises(IndexError):
            g.forward(z, {"w": [1, 2, 3]})

    def test_non_trainable_input_excluded_from_gradients(self):
        g = Graph()
        x = g.input("x", (2,), trainable=True)
        frozen = g.input("frozen", (2,), trainable=False)
        z = g.sum(g.add(x, frozen))
        feeds = {"x": [1, 2], "frozen": [3, 4]}
        grads = g.gradients(z, feeds)
        self.assertIn("x", grads)
        self.assertNotIn("frozen", grads)
        self.assertEqual(g.trainable_names, ["x"])

    def test_unreferenced_trainable_input_gets_zero_gradient(self):
        g = Graph()
        x = g.input("x", (2,))
        unused = g.input("unused", (2, 2))
        z = g.sum(x)
        grads = g.gradients(z, {"x": [1, 2], "unused": [[0, 0], [0, 0]]})
        self.assertEqual(grads["unused"], [[0, 0], [0, 0]])
        self.assertEqual(grads["x"], [1, 1])

    def test_constant_only_graph(self):
        g = Graph()
        z = g.sum(g.constant([[1, 2], [3, 4]]))
        self.assertEqual(g.forward(z, {}), 10)
        self.assertEqual(g.gradients(z, {}), {})

    def test_repeated_forward_calls_are_independent(self):
        g = Graph()
        x = g.input("x", (2,))
        z = g.sum(g.multiply(x, x))
        self.assertEqual(g.forward(z, {"x": [1, 2]}), 5)
        self.assertEqual(g.forward(z, {"x": [3, 4]}), 25)
        grads = g.gradients(z, {"x": [3, 4]})
        self.assertEqual(grads["x"], [6, 8])

    def test_feed_mutation_does_not_escape_into_graph_state(self):
        g = Graph()
        x = g.input("x", (2,))
        z = g.sum(x)
        feeds = {"x": [1, 2]}
        g.forward(z, feeds)
        feeds["x"][0] = 99
        # 再次前向使用外部当前值，但缓存不会反向修改调用方之外的结构
        self.assertEqual(g.forward(z, feeds), 101)

    def test_nested_where_lazy_evaluation(self):
        g = Graph()
        x = g.input("x", (3,))
        f1 = g.input("f1", ())
        f2 = g.input("f2", ())
        bad = g.gather(x, g.constant([42]), axis=0)  # 永远越界
        inner = g.where(f2, g.sum(x), bad)
        z = g.where(f1, g.constant(7), inner)

        # f1 为真：内层 where（含非法索引分支）整体不执行
        feeds = {"x": [1, 2, 3], "f1": 1, "f2": 0}
        self.assertEqual(g.forward(z, feeds), 7)
        self.assertEqual(
            g.gradients(z, feeds)["x"],
            [0, 0, 0],
        )


if __name__ == "__main__":
    unittest.main()
