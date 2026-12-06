"""共享节点两路贡献累加，以及重复索引与共享节点同时出现的组合测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import Graph


class SharedNodeTest(unittest.TestCase):
    def test_diamond_dag_accumulates_two_paths(self):
        # t = x + 1；z = sum(t * t)，t 被两个乘法输入同时引用
        g = Graph()
        x = g.input("x", (2,))
        ones = g.constant([1, 1])
        t = g.add(x, ones)
        z = g.sum(g.multiply(t, t))

        feeds = {"x": [3, 5]}
        # t = [4, 6]，z = 16 + 36 = 52
        self.assertEqual(g.forward(z, feeds), 52)
        # dz/dx = 2t = [8, 12]
        self.assertEqual(g.gradients(z, feeds)["x"], [8, 12])

    def test_shared_intermediate_into_separate_sums(self):
        # h = x * 2；z = sum(h) + sum(h)，同一节点贡献两次
        g = Graph()
        x = g.input("x", (2,))
        two = g.constant([2, 2])
        h = g.multiply(x, two)
        z = g.add(g.sum(h), g.sum(h))

        feeds = {"x": [3, 4]}
        self.assertEqual(g.forward(z, feeds), 28)
        self.assertEqual(g.gradients(z, feeds)["x"], [4, 4])

    def test_repeated_index_and_shared_node_together(self):
        # gather 的重复索引把梯度散加回同一格；w 同时被 gather 与乘法两路引用
        g = Graph()
        w = g.input("w", (3,))
        idx = g.constant([0, 0, 2])
        gathered = g.gather(w, idx, axis=0)       # [w0, w0, w2]
        doubled = g.multiply(w, g.constant([2, 2, 2]))
        z = g.add(g.sum(gathered), g.sum(doubled))

        feeds = {"w": [1, 2, 3]}
        # s1 = 1+1+3 = 5；s2 = 2+4+6 = 12；z = 17
        self.assertEqual(g.forward(z, feeds), 17)
        grads = g.gradients(z, feeds)["w"]
        # w0：gather 两路 (2) + 乘法一路 (2) = 4
        # w1：仅乘法一路 = 2
        # w2：gather 一路 (1) + 乘法一路 (2) = 3
        self.assertEqual(grads, [4, 2, 3])

    def test_three_way_reference(self):
        # 同一节点被三处引用，梯度应累加三次
        g = Graph()
        x = g.input("x", ())
        t = g.add(x, g.constant(10))
        z = g.add(g.add(t, t), t)
        feeds = {"x": 5}
        self.assertEqual(g.forward(z, feeds), 45)  # 3 * 15
        self.assertEqual(g.gradients(z, feeds)["x"], 3)


if __name__ == "__main__":
    unittest.main()
