"""有理数精确计算测试，以及与有限差分数值梯度的交叉核对。"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import Graph


class RationalTest(unittest.TestCase):
    def test_broadcast_multiply_reduce_exact_fractions(self):
        g = Graph()
        row = g.input("row", (1, 2))
        col = g.constant([[Fraction(1, 3)], [Fraction(1, 2)]])
        product = g.multiply(col, row)  # (2,2) 广播
        z = g.sum(product)

        feeds = {"row": [[Fraction(1, 2), Fraction(1, 4)]]}
        value = g.forward(z, feeds)
        # (1/3+1/2)*(1/2+1/4) = 5/6 * 3/4 = 5/8
        self.assertEqual(value, Fraction(5, 8))
        self.assertIsInstance(value, Fraction)

        grads = g.gradients(z, feeds)
        # d/d(row 元素) = 列向和 = 1/3 + 1/2 = 5/6
        self.assertEqual(grads["row"], [[Fraction(5, 6), Fraction(5, 6)]])
        for item in grads["row"][0]:
            self.assertIsInstance(item, Fraction)

    def test_rational_gather_with_repeated_index(self):
        g = Graph()
        w = g.input("w", (2,))
        idx = g.constant([0, 0, 1])
        z = g.sum(
            g.multiply(
                g.gather(w, idx, axis=0),
                g.constant(
                    [Fraction(1, 2), Fraction(1, 3), Fraction(1, 6)]
                ),
            )
        )
        feeds = {"w": [Fraction(1, 4), Fraction(2, 5)]}
        # 取到 [w0, w0, w1]
        # z = w0*(1/2+1/3) + w1*(1/6) = w0*5/6 + w1/6
        self.assertEqual(
            g.forward(z, feeds),
            Fraction(1, 4) * Fraction(5, 6) + Fraction(2, 5) * Fraction(1, 6),
        )
        grads = g.gradients(z, feeds)["w"]
        self.assertEqual(grads[0], Fraction(5, 6))
        self.assertEqual(grads[1], Fraction(1, 6))

    def test_integer_stays_integer(self):
        g = Graph()
        x = g.input("x", (2, 2))
        z = g.sum(g.multiply(x, x))
        feeds = {"x": [[1, 2], [3, 4]]}
        self.assertEqual(g.forward(z, feeds), 30)
        grads = g.gradients(z, feeds)["x"]
        self.assertEqual(grads, [[2, 4], [6, 8]])
        for row in grads:
            for cell in row:
                self.assertIsInstance(cell, int)


class FiniteDifferenceTest(unittest.TestCase):
    """用浮点合成数据做有限差分，与解析梯度交叉核对。"""

    @staticmethod
    def _numeric_gradient(graph, target, feeds, name, path, eps=1e-6):
        def perturb(delta):
            if not path:
                # 标量输入：feads[name] 本身就是不可变数值，整体替换。
                saved = feeds[name]
                feeds[name] = saved + delta
                value = graph.forward(target, feeds)
                feeds[name] = saved
                return value
            node = feeds[name]
            cursor = node
            for axis in path[:-1]:
                cursor = cursor[axis]
            saved = cursor[path[-1]]
            cursor[path[-1]] = saved + delta
            value = graph.forward(target, feeds)
            cursor[path[-1]] = saved
            return value

        return (perturb(eps) - perturb(-eps)) / (2 * eps)

    def _assert_paths(self, graph, target, feeds, shape_prefix=None):
        shape_prefix = shape_prefix or []
        grads = graph.gradients(target, feeds)
        for name, shape in ((n, s) for n, s in self.shapes.items()):
            if name not in grads:
                continue

            def walk(shape, prefix):
                if not shape:
                    numeric = self._numeric_gradient(
                        graph, target, feeds, name, prefix
                    )
                    analytic = grads[name]
                    for axis in prefix:
                        analytic = analytic[axis]
                    self.assertAlmostEqual(analytic, numeric, places=6)
                    return
                for i in range(shape[0]):
                    walk(shape[1:], prefix + [i])
            walk(self.shapes[name], [])

    def test_matches_finite_differences(self):
        g = Graph()
        a = g.input("a", (2, 3))
        b = g.input("b", (3,))
        c = g.input("c", (2, 1))
        s = g.input("s", ())
        t = g.add(a, b)
        u = g.multiply(t, c)
        v = g.multiply(u, s)
        target = g.sum(v)

        feeds = {
            "a": [[0.3, -0.5, 1.2], [2.0, -1.0, 0.7]],
            "b": [0.4, 0.1, -0.2],
            "c": [[1.5], [-0.8]],
            "s": 0.6,
        }
        self.shapes = {"a": (2, 3), "b": (3,), "c": (2, 1), "s": ()}
        self._assert_paths(g, target, feeds)

    def test_gather_matches_finite_differences(self):
        g = Graph()
        w = g.input("w", (4,))
        idx = g.constant([0, 2, 2, 3])  # 含重复索引
        got = g.gather(w, idx, axis=0)
        target = g.sum(
            g.multiply(got, g.constant([0.5, -1.5, 2.0, 0.25]))
        )
        feeds = {"w": [0.7, -1.1, 0.3, 2.2]}
        self.shapes = {"w": (4,)}
        self._assert_paths(g, target, feeds)


if __name__ == "__main__":
    unittest.main()
