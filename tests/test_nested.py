"""嵌套 list 张量工具的单元测试（合成整数数据）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniad import nested as N
from miniad.errors import MiniADError


class ShapeAndZerosTest(unittest.TestCase):
    def test_shape_scalar_and_nested(self):
        self.assertEqual(N.shape_of(5), ())
        self.assertEqual(N.shape_of([1, 2, 3]), (3,))
        self.assertEqual(N.shape_of([[1, 2], [3, 4]]), (2, 2))

    def test_zeros_shape_and_independent_cells(self):
        z = N.zeros((2, 3))
        self.assertEqual(z, [[0, 0, 0], [0, 0, 0]])
        z[0][0] = 9
        # 各格必须是独立单元，改一个不影响其它
        self.assertEqual(z[1][0], 0)

    def test_clone_is_structurally_independent(self):
        src = [[1, 2], [3, 4]]
        copy = N.clone_tree(src)
        copy[0][0] = 99
        self.assertEqual(src[0][0], 1)


class BroadcastShapeTest(unittest.TestCase):
    def test_equal_and_prefix_dims(self):
        self.assertEqual(N.broadcast_shape((3,), (2, 3)), (2, 3))
        self.assertEqual(N.broadcast_shape((1, 3), (2, 1)), (2, 3))
        self.assertEqual(N.broadcast_shape((), (2, 3)), (2, 3))

    def test_incompatible(self):
        with self.assertRaises(MiniADError):
            N.broadcast_shape((3,), (4,))


class BroadcastToTest(unittest.TestCase):
    def test_scalar_to_matrix(self):
        out = N.broadcast_to(7, (2, 2))
        self.assertEqual(out, [[7, 7], [7, 7]])

    def test_row_and_column_broadcast(self):
        row = N.broadcast_to([1, 2, 3], (2, 3))
        self.assertEqual(row, [[1, 2, 3], [1, 2, 3]])
        col = N.broadcast_to([[1], [2]], (2, 3))
        self.assertEqual(col, [[1, 1, 1], [2, 2, 2]])

    def test_broadcast_result_is_independent_structure(self):
        out = N.broadcast_to([1], (3,))
        out[0] = 5
        self.assertEqual(out[1], 1)


class ReduceTest(unittest.TestCase):
    def test_reduce_axis0_axis1_and_all(self):
        data = [[1, 2, 3], [4, 5, 6]]
        self.assertEqual(N.reduce_sum(data, 0), [5, 7, 9])
        self.assertEqual(N.reduce_sum(data, 1), [6, 15])
        self.assertEqual(N.reduce_sum(data, None), 21)

    def test_reduce_negative_and_multiple_axes(self):
        data = [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]  # (2,2,2)
        self.assertEqual(N.reduce_sum(data, -1), [[3, 7], [11, 15]])
        self.assertEqual(N.reduce_sum(data, (0, 2)), [14, 22])

    def test_keepdim_variant(self):
        data = [[1, 2, 3], [4, 5, 6]]
        self.assertEqual(
            N.reduce_axis_keepdim(data, 0, keepdim=True),
            [[5, 7, 9]],
        )


class SumToShapeTest(unittest.TestCase):
    def test_sum_to_smaller_shape(self):
        grad = [[1, 1, 1], [1, 1, 1]]
        # 归约掉第 0 维：每列两行求和
        self.assertEqual(N.sum_to_shape(grad, (3,)), [2, 2, 2])
        self.assertEqual(N.sum_to_shape(grad, (1, 3)), [[2, 2, 2]])
        # 归约掉第 1 维：每行三列求和（均匀数据下两行都是 3）
        self.assertEqual(N.sum_to_shape(grad, (2, 1)), [[3], [3]])
        self.assertEqual(N.sum_to_shape(grad, ()), 6)

    def test_sum_to_shape_nonuniform_values(self):
        grad = [[1, 2, 3], [4, 5, 6]]
        self.assertEqual(N.sum_to_shape(grad, (2, 1)), [[6], [15]])
        self.assertEqual(N.sum_to_shape(grad, (1, 3)), [[5, 7, 9]])
        self.assertEqual(N.sum_to_shape(grad, (3,)), [5, 7, 9])
        self.assertEqual(N.sum_to_shape(grad, ()), 21)

    def test_sum_to_impossible_shape_raises(self):
        with self.assertRaises(MiniADError):
            N.sum_to_shape([[1, 2], [3, 4]], (3,))


class GatherHelpersTest(unittest.TestCase):
    def test_forward_axis0_with_repeated_index(self):
        params = [[1, 2], [3, 4], [5, 6]]
        out = N.gather_forward(params, [0, 0, 2], 0)
        self.assertEqual(out, [[1, 2], [1, 2], [5, 6]])

    def test_backward_scatters_repeated_index_into_same_cell(self):
        params = [[1, 2], [3, 4], [5, 6]]
        grad_output = [[1, 1], [10, 10], [100, 100]]
        grad = N.gather_backward(params, [0, 0, 2], grad_output, 0)
        self.assertEqual(grad, [[11, 11], [0, 0], [100, 100]])

    def test_backward_axis1(self):
        params = [[1, 2, 3], [4, 5, 6]]
        # 索引形状 (1,3)，输出形状 (2,1,3)
        grad_output = [[[7, 7, 8]], [[9, 10, 10]]]
        grad = N.gather_backward(params, [[0, 0, 1]], grad_output, 1)
        # index 0 出现两次：列 0 累加两路；index 1 一路；列 2 无引用为 0
        self.assertEqual(grad, [[14, 8, 0], [19, 10, 0]])


if __name__ == "__main__":
    unittest.main()
