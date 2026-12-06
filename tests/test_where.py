"""标量条件分支测试：只执行一个分支，未执行分支不求值。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import Graph


class WhereTest(unittest.TestCase):
    def build_graph_with_invalid_untaken_branch(self):
        g = Graph()
        x = g.input("x", (3,))
        y = g.input("y", (3,))  # 只被 else 的有效子图使用
        flag = g.input("flag", ())

        good_idx = g.constant([0, 1])
        bad_idx = g.constant([5])  # 对长度 3 的轴永远越界
        then_node = g.sum(g.gather(x, good_idx, axis=0))  # x0 + x1
        invalid_node = g.gather(x, bad_idx, axis=0)       # 非法索引
        safe_else = g.sum(y)
        # 外层 where 的未执行分支里再挂一个含非法索引的节点：
        # 只要不被选中，它就不会被求值。
        guarded = g.where(flag, then_node, safe_else)
        z = g.where(flag, guarded, invalid_node)
        return g, z

    def test_taken_branch_never_evaluates_invalid_indices(self):
        g, z = self.build_graph_with_invalid_untaken_branch()
        feeds = {"x": [1, 2, 3], "y": [7, 8, 9], "flag": 1}
        # 条件为真：含越界索引 5 的分支完全不求值，前向正常
        self.assertEqual(g.forward(z, feeds), 3)
        grads = g.gradients(z, feeds)
        self.assertEqual(grads["x"], [1, 1, 0])
        # y 只出现在未执行分支里，梯度按原形状补零
        self.assertEqual(grads["y"], [0, 0, 0])

    def test_untaken_invalid_branch_raises_when_selected(self):
        g, z = self.build_graph_with_invalid_untaken_branch()
        feeds = {"x": [1, 2, 3], "y": [7, 8, 9], "flag": 0}
        # 条件为假：非法分支被选中，求值时才抛 IndexError
        with self.assertRaises(IndexError):
            g.forward(z, feeds)

    def test_else_branch_forward_and_gradient(self):
        g = Graph()
        x = g.input("x", (3,))
        y = g.input("y", (3,))
        flag = g.input("flag", ())
        then_node = g.sum(x)
        else_node = g.sum(g.multiply(y, g.constant([2, 2, 2])))
        z = g.where(flag, then_node, else_node)

        feeds_then = {"x": [1, 2, 3], "y": [4, 5, 6], "flag": 1}
        feeds_else = {"x": [1, 2, 3], "y": [4, 5, 6], "flag": 0}

        self.assertEqual(g.forward(z, feeds_then), 6)
        grads_then = g.gradients(z, feeds_then)
        self.assertEqual(grads_then["x"], [1, 1, 1])
        self.assertEqual(grads_then["y"], [0, 0, 0])

        self.assertEqual(g.forward(z, feeds_else), 30)
        grads_else = g.gradients(z, feeds_else)
        self.assertEqual(grads_else["x"], [0, 0, 0])
        self.assertEqual(grads_else["y"], [2, 2, 2])

    def test_shared_node_used_by_both_branches(self):
        # 同一节点出现在两个分支里；哪条分支执行，就只累积哪条路径
        g = Graph()
        x = g.input("x", (3,))
        flag = g.input("flag", ())
        shared = g.multiply(x, g.constant([2, 2, 2]))
        then_node = g.sum(shared)                 # 2*sum(x)
        else_node = g.sum(g.gather(shared, g.constant([0, 0]), 0))
        z = g.where(flag, then_node, else_node)

        feeds_true = {"x": [1, 2, 3], "flag": 1}
        feeds_false = {"x": [1, 2, 3], "flag": 0}

        self.assertEqual(g.forward(z, feeds_true), 12)
        self.assertEqual(g.gradients(z, feeds_true)["x"], [2, 2, 2])

        # else: gather 到 [2x0, 2x0] = [2, 2]，和为 4；梯度只回到 x0
        self.assertEqual(g.forward(z, feeds_false), 4)
        self.assertEqual(g.gradients(z, feeds_false)["x"], [4, 0, 0])

    def test_non_scalar_condition_rejected(self):
        g = Graph()
        x = g.input("x", (2,))
        flag = g.input("flag", (2,))
        z = g.where(flag, g.sum(x), g.constant(0))
        with self.assertRaises(Exception):
            g.forward(z, {"x": [1, 2], "flag": [1, 0]})


if __name__ == "__main__":
    unittest.main()
