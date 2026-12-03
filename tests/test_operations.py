"""四个基础操作在 ``apply_op`` 层面的精确数值与影响传播测试。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grayscale_preview import (  # noqa: E402
    CropOp,
    FilterOp,
    MirrorOp,
    SampleOp,
)
from grayscale_preview.engine import apply_op  # noqa: E402


def grid(rows):
    return [list(row) for row in rows]


class CropOperationTests(unittest.TestCase):
    IMG = grid(
        [
            [0, 1, 2, 3, 4],
            [10, 11, 12, 13, 14],
            [20, 21, 22, 23, 24],
            [30, 31, 32, 33, 34],
        ]
    )
    # 源坐标保密区 [0,2)x[0,2) -> 前两行前两列
    TAINT = [
        [True, True, False, False, False],
        [True, True, False, False, False],
        [False, False, False, False, False],
        [False, False, False, False, False],
    ]

    def test_crop_values_and_taint_remap(self):
        values, taint = apply_op(CropOp(1, 1, 3, 4), self.IMG, self.TAINT)
        self.assertEqual(
            values,
            [
                [11, 12, 13],
                [21, 22, 23],
            ],
        )
        self.assertEqual(
            taint,
            [
                [True, False, False],  # 原 (1,1) 属保密区，(1,2) 不属
                [False, False, False],
            ],
        )

    def test_crop_can_remove_secret_entirely(self):
        values, taint = apply_op(CropOp(2, 2, 4, 5), self.IMG, self.TAINT)
        self.assertEqual(values, [[22, 23, 24], [32, 33, 34]])
        self.assertFalse(any(any(row) for row in taint))

    def test_crop_out_of_bounds_raises(self):
        with self.assertRaises(ValueError):
            apply_op(CropOp(0, 0, 5, 5), self.IMG, self.TAINT)


class MirrorOperationTests(unittest.TestCase):
    IMG = grid(
        [
            [0, 1, 2, 3, 4],
            [10, 11, 12, 13, 14],
            [20, 21, 22, 23, 24],
            [30, 31, 32, 33, 34],
        ]
    )
    TAINT = [
        [True, True, False, False, False],
        [True, True, False, False, False],
        [False, False, False, False, False],
        [False, False, False, False, False],
    ]

    def test_horizontal_flips_columns(self):
        values, taint = apply_op(MirrorOp("horizontal"), self.IMG, self.TAINT)
        self.assertEqual(values[0], [4, 3, 2, 1, 0])
        self.assertEqual(values[1], [14, 13, 12, 11, 10])
        # 原保密格 (0,0)/(0,1) 映射到 (0,4)/(0,3)
        self.assertEqual(
            taint[0], [False, False, False, True, True]
        )
        self.assertEqual(
            taint[1], [False, False, False, True, True]
        )
        self.assertFalse(any(taint[2]))
        self.assertFalse(any(taint[3]))

    def test_vertical_flips_rows(self):
        values, taint = apply_op(MirrorOp("vertical"), self.IMG, self.TAINT)
        self.assertEqual(values[0], [30, 31, 32, 33, 34])
        self.assertEqual(values[3], [0, 1, 2, 3, 4])
        self.assertEqual(
            taint[2], [True, True, False, False, False]
        )  # 原第 1 行 -> 新第 2 行
        self.assertEqual(
            taint[3], [True, True, False, False, False]
        )  # 原第 0 行 -> 新第 3 行

    def test_both_flips(self):
        values, taint = apply_op(MirrorOp("both"), self.IMG, self.TAINT)
        self.assertEqual(values[0], [34, 33, 32, 31, 30])
        # (y,x) -> (H-1-y, W-1-x)：(0,0) -> (3,4)
        self.assertTrue(taint[3][4])
        self.assertTrue(taint[3][3])
        self.assertTrue(taint[2][4])
        self.assertTrue(taint[2][3])
        self.assertEqual(
            [(y, x) for y, row in enumerate(taint) for x, ok in enumerate(row) if ok],
            [(2, 3), (2, 4), (3, 3), (3, 4)],
        )


class FilterOperationTests(unittest.TestCase):
    IMG = grid(
        [
            [1, 2, 3],
            [4, 5, 6],
            [7, 8, 9],
        ]
    )

    def test_single_center_tap_is_identity(self):
        taint = [[False] * 3 for _ in range(3)]
        taint[0][0] = True
        kernel = [[0, 0, 0], [0, 1, 0], [0, 0, 0]]
        values, new_taint = apply_op(FilterOp(kernel, normalize=False), self.IMG, taint)
        self.assertEqual(values, self.IMG)
        # 只有中心正权重 tap，输出 (y,x) 只依赖自身 -> 掩码原样
        self.assertEqual(new_taint, taint)

    def test_one_by_one_kernel(self):
        taint = [[True, False, False], [False, False, False], [False, False, False]]
        values, new_taint = apply_op(FilterOp([[1]], normalize=False), self.IMG, taint)
        self.assertEqual(values, self.IMG)
        self.assertEqual(new_taint, taint)

    def test_all_ones_average_hand_computed(self):
        # 3x3 全 1、半入平均。角点 (0,0) 经钳制采样和为 21 -> 21/9 -> 2。
        op = FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]])
        values, _ = apply_op(op, self.IMG, [[False] * 3 for _ in range(3)])
        self.assertEqual(values[0][0], 2)
        self.assertEqual(values[1][1], 5)  # 45/9
        self.assertEqual(values[2][2], 8)  # 72/9
        # 全部九个值的独立手算表（clamp 边界 + 半入平均；底行经边界重复
        # 扩展后均值被拉低，故不是原图底行 [7,8,9]）。
        self.assertEqual(
            values,
            [
                [2, 3, 4],
                [4, 5, 6],
                [6, 7, 8],
            ],
        )

    def test_floor_rounding(self):
        op = FilterOp(
            [[1, 1, 1], [1, 1, 1], [1, 1, 1]], rounding="floor"
        )
        values, _ = apply_op(op, self.IMG, [[False] * 3 for _ in range(3)])
        self.assertEqual(values[0][0], 2)  # 21 // 9
        self.assertEqual(values[0][1], 3)  # 27 // 9 = 3

    def test_weighted_sum_mode_excludes_zero_weights(self):
        # 2x2 核，锚点 (1,1)（默认 kh//2）：唯一正权重位 (1,1) 即自身。
        img = [[100, 1], [1, 1]]
        taint = [[False] * 2 for _ in range(2)]
        values, _ = apply_op(
            FilterOp([[0, 0], [0, 1]], normalize=False), img, taint
        )
        self.assertEqual(values, img)

    def test_all_zero_kernel_is_constant_zero_and_no_taint(self):
        taint = [[True, True], [True, False]]
        values, new_taint = apply_op(
            FilterOp([[0, 0], [0, 0]], normalize=True),
            [[5, 6], [7, 8]],
            taint,
        )
        self.assertEqual(values, [[0, 0], [0, 0]])
        self.assertFalse(any(any(row) for row in new_taint))

    def test_zero_weight_tap_does_not_propagate_secret(self):
        """构造 (1,1) 只能经零权重角核位依赖保密像素 (0,0) 的情形。"""
        taint = [[True, False, False], [False, False, False], [False, False, False]]
        zero_corner = [[0, 1, 1], [1, 1, 1], [1, 1, 1]]
        _, t_with_zero = apply_op(FilterOp(zero_corner, normalize=False),
                                   [[0] * 3 for _ in range(3)], taint)
        self.assertFalse(t_with_zero[1][1])
        self.assertEqual(
            [(y, x) for y, row in enumerate(t_with_zero) for x, ok in enumerate(row) if ok],
            [(0, 0), (0, 1), (1, 0)],
        )
        # 同一核把该角位权重改为 1 后，(1,1) 立即被标记。
        all_ones = [[1, 1, 1], [1, 1, 1], [1, 1, 1]]
        _, t_full = apply_op(FilterOp(all_ones, normalize=False),
                              [[0] * 3 for _ in range(3)], taint)
        self.assertTrue(t_full[1][1])

    def test_boundary_clamp_propagates_corner_secret(self):
        """保密像素仅在左上角 (0,0)；3x3 全正权滤波后 2x2 左上块受影响。"""
        img = [[10, 10, 10], [10, 10, 10], [10, 10, 10]]
        img[0][0] = 999
        taint = [[True, False, False], [False, False, False], [False, False, False]]
        _, new_taint = apply_op(
            FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]]), img, taint
        )
        self.assertEqual(
            new_taint,
            [
                [True, True, False],
                [True, True, False],
                [False, False, False],
            ],
        )


class SampleOperationTests(unittest.TestCase):
    IMG = [[10 * y + x for x in range(4)] for y in range(4)]

    def test_default_stride_two(self):
        taint = [
            [True, True, False, False],
            [True, True, False, False],
            [False, False, False, False],
            [False, False, False, False],
        ]
        values, new_taint = apply_op(SampleOp(), self.IMG, taint)
        self.assertEqual(values, [[0, 2], [20, 22]])
        self.assertEqual(new_taint, [[True, False], [False, False]])

    def test_offset_and_per_axis_steps(self):
        # offset=1 抽取索引 [1,3]；保密标记放在被采样的 (1,1) 上。
        taint = [[False] * 4 for _ in range(4)]
        taint[1][1] = True
        values, new_taint = apply_op(
            SampleOp(step_y=2, step_x=2, offset_y=1, offset_x=1),
            self.IMG,
            taint,
        )
        self.assertEqual(values, [[11, 13], [31, 33]])
        self.assertEqual(new_taint, [[True, False], [False, False]])

    def test_per_axis_step_tuple_semantics(self):
        img = [[y * 10 + x for x in range(5)] for y in range(5)]
        values, _ = apply_op(SampleOp(step_y=2, step_x=3), img,
                              [[False] * 5 for _ in range(5)])
        self.assertEqual(
            values,
            [
                [0, 3],
                [20, 23],
                [40, 43],
            ],
        )

    def test_offset_beyond_size_raises(self):
        with self.assertRaises(ValueError):
            apply_op(SampleOp(offset_y=4), self.IMG,
                     [[False] * 4 for _ in range(4)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
