"""Gather 取值与散加梯度测试（含重复索引）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import Graph


class GatherTest(unittest.TestCase):
    def test_axis0_repeated_index_scatter_adds_into_same_cell(self):
        g = Graph()
        w = g.input("w", (3,))
        idx = g.constant([0, 0, 2])
        z = g.sum(g.gather(w, idx, axis=0))

        feeds = {"w": [1, 2, 3]}
        # 取到 [w0, w0, w2]，前向 = 1 + 1 + 3 = 5
        self.assertEqual(g.forward(z, feeds), 5)
        grads = g.gradients(z, feeds)
        # 索引 0 重复两次 -> 同一格累加两路贡献
        self.assertEqual(grads["w"], [2, 0, 1])

    def test_axis1_nested_indices(self):
        g = Graph()
        p = g.input("p", (2, 3))
        # 索引形状 (2,1)，输出形状 = (2,2,1)
        idx = g.constant([[0], [2]])
        got = g.gather(p, idx, axis=1)
        z = g.sum(got)

        feeds = {"p": [[1, 2, 3], [4, 5, 6]]}
        # 共享的索引树 (2,1) 在参数每一行上各取一次：
        # 行 0 取 [1,1]，行 1 取 [6,6]，总和 14
        self.assertEqual(g.forward(z, feeds), 14)
        grads = g.gradients(z, feeds)["p"]
        # 每行独立：行 0 列 0 被引用一次，行 1 列 2 被引用一次
        self.assertEqual(grads, [[1, 0, 1], [1, 0, 1]])

    def test_axis1_repeated_nested_indices(self):
        g = Graph()
        p = g.input("p", (2, 3))
        # 索引形状 (1,3)：在参数每一行上都取这组索引，重复索引散加回同一格。
        # 输出形状 = (2,) + (1,3) + () = (2,1,3)
        idx = g.constant([[0, 0, 1]])
        got = g.gather(p, idx, axis=1)
        z = g.sum(got)

        feeds = {"p": [[1, 2, 3], [4, 5, 6]]}
        # 行 0 取 [1,1,2]（和 4）；行 1 取 [4,4,5]（和 13），总和 17
        self.assertEqual(g.forward(z, feeds), 17)
        grads = g.gradients(z, feeds)["p"]
        # 行 0：列 0 两次、列 1 一次、列 2 零次
        # 行 1：列 0 两次、列 1 一次、列 2 零次
        self.assertEqual(grads, [[2, 1, 0], [2, 1, 0]])

    def test_negative_axis(self):
        g = Graph()
        p = g.input("p", (2, 3))
        idx = g.constant([0, 2])
        z = g.sum(g.gather(p, idx, axis=-1))
        feeds = {"p": [[1, 2, 3], [4, 5, 6]]}
        # 取到 [[1,3],[4,6]]，和为 14
        self.assertEqual(g.forward(z, feeds), 14)
        self.assertEqual(
            g.gradients(z, feeds)["p"],
            [[1, 0, 1], [1, 0, 1]],
        )

    def test_indices_as_input_gets_zero_gradient(self):
        g = Graph()
        w = g.input("w", (3,))
        idx = g.input("idx", (2,), trainable=True)
        z = g.sum(g.gather(w, idx, axis=0))
        feeds = {"w": [1, 2, 3], "idx": [2, 2]}
        self.assertEqual(g.forward(z, feeds), 6)
        grads = g.gradients(z, feeds)
        self.assertEqual(grads["w"], [0, 0, 2])
        # 整数索引不可导：即使标记可训练也返回同形状全 0 梯度
        self.assertEqual(grads["idx"], [0, 0])

    def test_gather_then_elementwise_chain(self):
        # z = sum(gather(w, [1,1]) * [10,20])
        g = Graph()
        w = g.input("w", (3,))
        idx = g.constant([1, 1])
        got = g.gather(w, idx, axis=0)
        z = g.sum(g.multiply(got, g.constant([10, 20])))
        feeds = {"w": [1, 2, 3]}
        self.assertEqual(g.forward(z, feeds), 60)
        # w1 被两条带权路径引用：10 + 20 = 30
        self.assertEqual(g.gradients(z, feeds)["w"], [0, 30, 0])


if __name__ == "__main__":
    unittest.main()
