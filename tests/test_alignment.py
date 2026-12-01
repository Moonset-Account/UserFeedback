"""单笔对齐测试：端点约束、单调不跳过、瓶颈优先、平局比距离和。"""

import unittest

from signature_verify import Point, align_cost_matrix, align_stroke


def pts(coords):
    return tuple(Point(x, y) for x, y in coords)


class TestAlignmentMatrix(unittest.TestCase):
    def test_identical_points_diagonal(self):
        result = align_cost_matrix([[0.0, 5.0], [5.0, 0.0]])
        self.assertEqual(result.bottleneck, 0.0)
        self.assertEqual(result.sum_sq, 0.0)
        self.assertEqual(result.pairs, ((0, 0), (1, 1)))

    def test_endpoints_always_matched(self):
        # 无论内部代价如何，首对 (0,0)、末对 (m-1,n-1) 必须出现。
        matrix = [
            [4.0, 100.0, 100.0],
            [100.0, 1.0, 100.0],
            [100.0, 100.0, 9.0],
        ]
        result = align_cost_matrix(matrix)
        self.assertEqual(result.pairs[0], (0, 0))
        self.assertEqual(result.pairs[-1], (2, 2))
        self.assertIn((1, 1), result.pairs)

    def test_bottleneck_dominates_sum(self):
        # 3x3：对角中路代价 5，绕开它只能贴着边行走一圈 6。
        # 边路虽然格多，但关键在于其瓶颈 6 > 对角路的瓶颈 5，
        # 因此即使要比较距离和，也是瓶颈更小的对角路胜出。
        matrix = [
            [0.0, 6.0, 6.0],
            [6.0, 5.0, 6.0],
            [6.0, 6.0, 0.0],
        ]
        result = align_cost_matrix(matrix)
        self.assertEqual(result.bottleneck, 5.0)
        self.assertEqual(result.sum_sq, 5.0)
        self.assertEqual(result.pairs, ((0, 0), (1, 1), (2, 2)))

    def test_equal_bottleneck_prefers_smaller_sum(self):
        # 3x3：四角为 9，内部为 1。任何格路都经过两个角，瓶颈恒为 9；
        # 走对角穿过内部 1 的路径距离和最小（9+1+9=19）。
        matrix = [
            [9.0, 1.0, 1.0],
            [1.0, 1.0, 1.0],
            [1.0, 1.0, 9.0],
        ]
        result = align_cost_matrix(matrix)
        self.assertEqual(result.bottleneck, 9.0)
        self.assertEqual(result.sum_sq, 19.0)
        self.assertEqual(result.pairs, ((0, 0), (1, 1), (2, 2)))

    def test_monotone_no_skip_no_backtrack(self):
        # 检查所有返回路径：下标单调不减、每步增量在 {(1,0),(0,1),(1,1)}。
        matrix = [[float(i + j) for j in range(4)] for i in range(3)]
        pairs = align_cost_matrix(matrix).pairs
        for (i1, j1), (i2, j2) in zip(pairs, pairs[1:]):
            di, dj = i2 - i1, j2 - j1
            self.assertIn((di, dj), {(1, 0), (0, 1), (1, 1)})

    def test_repeated_correspondence_allowed(self):
        # 样点更密：模板 2 点对采样 4 点，允许模板点重复对应相邻样点。
        result = align_cost_matrix([
            [0.0, 25.0, 100.0, 225.0],
            [100.0, 25.0, 0.0, 25.0],
        ])
        self.assertEqual(result.pairs[0], (0, 0))
        self.assertEqual(result.pairs[-1], (1, 3))
        # 路径覆盖全部 4 个采样点（没有跳过样点）。
        self.assertEqual(sorted({j for _, j in result.pairs}), [0, 1, 2, 3])
        # 模板点 1 重复对应采样点 2、3。
        self.assertTrue(any(p == (1, 2) for p in result.pairs))
        self.assertTrue(any(p == (1, 3) for p in result.pairs))

    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            align_cost_matrix([])
        with self.assertRaises(ValueError):
            align_cost_matrix([[]])


class TestAlignmentGeometry(unittest.TestCase):
    def test_identical_strokes(self):
        stroke = pts([(0, 0), (1, 0), (2, 0)])
        result = align_stroke(stroke, stroke)
        self.assertEqual(result.bottleneck, 0.0)
        self.assertEqual(result.sum_sq, 0.0)
        self.assertEqual(
            result.pairs, ((0, 0), (1, 1), (2, 2))
        )

    def test_single_point_strokes(self):
        result = align_stroke(pts([(0, 0)]), pts([(3, 4)]))
        # 3^2 + 4^2 = 25
        self.assertEqual(result.bottleneck, 25.0)
        self.assertEqual(result.pairs, ((0, 0),))

    def test_extra_sample_point_routes_through_it(self):
        # 采样更密：首末点分别同点，中间多一个采样点，由模板点重复对应。
        template = pts([(0, 0), (5, 0), (10, 0)])
        sample = pts([(0, 0), (5, 0), (5, 0), (10, 0)])
        result = align_stroke(template, sample)
        self.assertEqual(result.bottleneck, 0.0)
        self.assertEqual(result.pairs[0], (0, 0))
        self.assertEqual(result.pairs[-1], (2, 3))
        # 模板点 1 重复对应相邻的两个采样点 1、2（同为 (5,0)）。
        self.assertIn((1, 1), result.pairs)
        self.assertIn((1, 2), result.pairs)
        # 模板点与采样点都没有被跳过。
        self.assertEqual(sorted({i for i, _ in result.pairs}), [0, 1, 2])
        self.assertEqual(sorted({j for _, j in result.pairs}), [0, 1, 2, 3])

    def test_drifted_stroke_bottleneck_is_worst_pair(self):
        template = pts([(0, 0), (0, 10)])
        sample = pts([(3, 0), (3, 10)])  # 整体横向偏移 3
        result = align_stroke(template, sample)
        self.assertEqual(result.bottleneck, 9.0)
        self.assertEqual(result.sum_sq, 18.0)

    def test_empty_stroke_rejected(self):
        with self.assertRaises(ValueError):
            align_stroke((), pts([(0, 0)]))


if __name__ == "__main__":
    unittest.main()
