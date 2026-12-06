"""广播 + 归约组合的前向/反向测试（合成整数小图）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import Graph
from miniad.errors import MiniADError


class BroadcastThenReduceTest(unittest.TestCase):
    def test_add_broadcast_then_full_reduce(self):
        # z = sum(x + b)，b 形状 (3,) 广播到 (2,3) 后整体归约
        g = Graph()
        x = g.input("x", (2, 3))
        b = g.input("b", (3,))
        z = g.sum(g.add(x, b))

        feeds = {"x": [[1, 2, 3], [4, 5, 6]], "b": [10, 20, 30]}
        # x+b = [[11,22,33],[14,25,36]]，总和 141
        self.assertEqual(g.forward(z, feeds), 141)
        grads = g.gradients(z, feeds)
        self.assertEqual(grads["x"], [[1, 1, 1], [1, 1, 1]])
        # b 的梯度沿被广播出去的第 0 维求和回原形状
        self.assertEqual(grads["b"], [2, 2, 2])

    def test_multiply_row_col_broadcast_then_reduce(self):
        # z = sum(col(2,1) * row(1,3))
        g = Graph()
        col = g.input("col", (2, 1))
        row = g.input("row", (1, 3))
        z = g.sum(g.multiply(col, row))

        feeds = {"col": [[2], [3]], "row": [[4, 5, 6]]}
        # 广播积 = [[8,10,12],[12,15,18]]，总和 75
        self.assertEqual(g.forward(z, feeds), 75)
        grads = g.gradients(z, feeds)
        # d/dcol = 行向求和：4+5+6=15
        self.assertEqual(grads["col"], [[15], [15]])
        # d/drow = 列向求和：2+3=5
        self.assertEqual(grads["row"], [[5, 5, 5]])

    def test_scalar_multiply_broadcast(self):
        g = Graph()
        a = g.input("a", ())  # 标量输入
        x = g.input("x", (2, 2))
        z = g.sum(g.multiply(a, x))

        feeds = {"a": 3, "x": [[1, 2], [3, 4]]}
        self.assertEqual(g.forward(z, feeds), 30)
        grads = g.gradients(z, feeds)
        self.assertEqual(grads["a"], 10)
        self.assertEqual(grads["x"], [[3, 3], [3, 3]])

    def test_explicit_broadcast_op(self):
        g = Graph()
        x = g.input("x", (1, 2))
        wide = g.broadcast(x, (3, 2))
        z = g.sum(wide)

        feeds = {"x": [[5, 7]]}
        self.assertEqual(g.forward(z, feeds), 36)
        grads = g.gradients(z, feeds)
        self.assertEqual(grads["x"], [[3, 3]])


class SumAxisTest(unittest.TestCase):
    def test_sum_axis0_gradient_is_ones_like(self):
        g = Graph()
        x = g.input("x", (2, 3))
        z = g.sum(g.sum(x, axis=0))  # 先归约再凑成标量目标

        feeds = {"x": [[1, 2, 3], [4, 5, 6]]}
        self.assertEqual(g.forward(z, feeds), 21)
        self.assertEqual(
            g.gradients(z, feeds)["x"],
            [[1, 1, 1], [1, 1, 1]],
        )

    def test_sum_axis1_keeps_shape_semantics(self):
        g = Graph()
        x = g.input("x", (2, 3))
        reduced = g.sum(x, axis=1)
        z = g.sum(reduced)

        feeds = {"x": [[1, 2, 3], [4, 5, 6]]}
        self.assertEqual(g.forward(z, feeds), 21)
        self.assertEqual(
            g.gradients(z, feeds)["x"],
            [[1, 1, 1], [1, 1, 1]],
        )

    def test_negative_axis(self):
        g = Graph()
        x = g.input("x", (2, 3))
        z = g.sum(g.sum(x, axis=-1))
        feeds = {"x": [[1, 2, 3], [4, 5, 6]]}
        self.assertEqual(g.forward(z, feeds), 21)
        self.assertEqual(
            g.gradients(z, feeds)["x"],
            [[1, 1, 1], [1, 1, 1]],
        )

    def test_multiple_axes_tuple(self):
        g = Graph()
        x = g.input("x", (2, 2, 2))
        kept = g.sum(x, axis=(0, 2))  # 结果形状 (2,)
        z = g.sum(kept)

        feeds = {"x": [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]}
        self.assertEqual(g.forward(z, feeds), 36)
        grads = g.gradients(z, feeds)["x"]
        self.assertEqual(
            grads,
            [[[1, 1], [1, 1]], [[1, 1], [1, 1]]],
        )

    def test_none_axis_reduces_everything(self):
        g = Graph()
        x = g.input("x", (2, 2))
        z = g.sum(x)
        feeds = {"x": [[1, 2], [3, 4]]}
        self.assertEqual(g.forward(z, feeds), 10)
        self.assertEqual(
            g.gradients(z, feeds)["x"],
            [[1, 1], [1, 1]],
        )

    def test_non_scalar_target_rejected(self):
        g = Graph()
        x = g.input("x", (2, 3))
        y = g.sum(x, axis=0)  # 形状 (3,)，不是标量
        with self.assertRaises(MiniADError):
            g.forward(y, {"x": [[1, 2, 3], [4, 5, 6]]})


if __name__ == "__main__":
    unittest.main()
