"""Conv2DSpec：参数校验、输出尺寸、膨胀核、精确坐标推回与截断。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest

from tileconv import Conv2DSpec, Rect
from tileconv.errors import SpecError


def spec(**overrides):
    base = dict(
        weights=((1, 2), (3, 4)),
        stride_rows=1,
        stride_cols=1,
        dilation_rows=1,
        dilation_cols=1,
        pad_top=0,
        pad_bottom=0,
        pad_left=0,
        pad_right=0,
    )
    base.update(overrides)
    return Conv2DSpec(**base)


class TestSpecValidation(unittest.TestCase):
    def test_reject_nonpositive_stride_dilation(self):
        with self.assertRaises(SpecError):
            spec(stride_rows=0)
        with self.assertRaises(SpecError):
            spec(dilation_cols=-1)

    def test_reject_negative_padding(self):
        with self.assertRaises(SpecError):
            spec(pad_top=-1)

    def test_reject_ragged_kernel(self):
        with self.assertRaises(SpecError):
            Conv2DSpec(
                weights=((1, 2), (3,)),
                stride_rows=1, stride_cols=1,
                dilation_rows=1, dilation_cols=1,
                pad_top=0, pad_bottom=0, pad_left=0, pad_right=0,
            )

    def test_clip_bounds_must_pair(self):
        with self.assertRaises(SpecError):
            spec(clip_min=-1)
        with self.assertRaises(SpecError):
            spec(clip_max=9)
        with self.assertRaises(SpecError):
            spec(clip_min=5, clip_max=2)

    def test_kernel_larger_than_padded_canvas(self):
        tiny = spec(pad_top=0, pad_bottom=0)
        with self.assertRaises(SpecError):
            tiny.output_size(1, 2)  # 1x2 输入放不下 2x2 核


class TestOutputSize(unittest.TestCase):
    def test_asymmetric_padding_output_size(self):
        # 5x5 输入，2x2 核，stride2，非对称填充 (top1,bottom2,left0,right1)
        s = spec(stride_rows=2, stride_cols=2,
                 pad_top=1, pad_bottom=2, pad_left=0, pad_right=1)
        # 行：(5+3-2)//2+1 = 4；列：(5+1-2)//2+1 = 3
        self.assertEqual(s.output_size(5, 5), (4, 3))

    def test_dilation_effective_kernel(self):
        s = spec(dilation_rows=3, dilation_cols=2)
        self.assertEqual(s.effective_kernel_rows, 4)  # (2-1)*3+1
        self.assertEqual(s.effective_kernel_cols, 3)  # (2-1)*2+1


class TestInputReadRect(unittest.TestCase):
    def test_single_point_no_padding(self):
        s = spec()
        # 输出点 (2,3) 读输入行[2,4) 列[3,5)
        self.assertEqual(
            s.input_read_rect(Rect(2, 3, 3, 4)),
            Rect(2, 3, 4, 5),
        )

    def test_block_union_is_single_dense_rect(self):
        s = spec(stride_rows=2, stride_cols=2)
        rect = s.input_read_rect(Rect(0, 0, 3, 2))
        # 行：首点 [0,2)，末点 y=2 -> [4,6)；列：末点 x=1 -> [2,4)
        self.assertEqual(rect, Rect(0, 0, 6, 4))

    def test_padding_shifts_read_rect_negative(self):
        s = spec(stride_rows=2, pad_top=3, pad_left=2)
        rect = s.input_read_rect(Rect(0, 0, 1, 1))
        # 行：2*0-3=-3 起，核高2 -> [-3,-1)；列：-2 起 -> [-2,0)
        self.assertEqual(rect, Rect(-3, -2, -1, 0))

    def test_dilation_expands_read_rect(self):
        s = spec(dilation_rows=2, dilation_cols=2)
        rect = s.input_read_rect(Rect(1, 1, 2, 2))
        # 有效核 3x3；行起点 1，终点 1+3=4
        self.assertEqual(rect, Rect(1, 1, 4, 4))

    def test_empty_output_maps_to_empty(self):
        self.assertTrue(spec().input_read_rect(Rect(2, 0, 2, 3)).is_empty)


class TestClip(unittest.TestCase):
    def test_saturation(self):
        s = spec(clip_min=-3, clip_max=7)
        self.assertEqual(s.clip_value(-100), -3)
        self.assertEqual(s.clip_value(100), 7)
        self.assertEqual(s.clip_value(4), 4)

    def test_no_clip_passthrough(self):
        self.assertEqual(spec().clip_value(10**9), 10**9)


if __name__ == "__main__":
    unittest.main()
