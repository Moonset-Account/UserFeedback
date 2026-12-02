"""卷积链尺寸推导与精确坐标推回（含逐层越界裁剪）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest

from tileconv import ChainSpec, Conv2DSpec, Rect, analyze_chain
from tileconv.chain import back_project, grid_dims, peak_pair_cells
from tileconv.geometry import EMPTY


def two_layer_chain():
    l0 = Conv2DSpec(
        weights=((1, -1), (2, 0)), stride_rows=2, stride_cols=2,
        dilation_rows=1, dilation_cols=1,
        pad_top=1, pad_bottom=0, pad_left=0, pad_right=1,
        bias=1, clip_min=-40, clip_max=40,
    )
    l1 = Conv2DSpec(
        weights=((1, 2), (0, -1)), stride_rows=2, stride_cols=2,
        dilation_rows=2, dilation_cols=2,
        pad_top=0, pad_bottom=1, pad_left=1, pad_right=0,
        bias=0, clip_min=-40, clip_max=40,
    )
    return ChainSpec(13, 9, (l0, l1))


class TestAnalysis(unittest.TestCase):
    def test_grid_dims_chain(self):
        chain = two_layer_chain()
        analyses = analyze_chain(chain)
        dims = grid_dims(analyses)
        # 13x9 -> 层0 -> 7x5 -> 层1 -> 3x2（由各层规格精确推导）
        self.assertEqual(dims[0], (13, 9))
        self.assertEqual(dims[1], (7, 5))
        self.assertEqual(
            dims[2],
            (analyses[1].output_rows, analyses[1].output_cols),
        )
        self.assertEqual(dims[2], (3, 2))

    def test_back_project_full_output_covers_grids(self):
        chain = two_layer_chain()
        analyses = analyze_chain(chain)
        out_rows = analyses[-1].output_rows
        out_cols = analyses[-1].output_cols
        full = Rect(0, 0, out_rows, out_cols)
        reads, stored = back_project(analyses, full)
        # 末层目标原样返回
        self.assertEqual(reads[-1], full)
        # 各层驻留矩形都被裁剪在自身激活网格内（边缘格可由填充补零，
        # 因而驻留矩形允许小于整张网格），且非空。
        dims = grid_dims(analyses)
        for index, (rows, cols) in enumerate(dims):
            rect = stored[index]
            self.assertGreaterEqual(rect.top, 0)
            self.assertGreaterEqual(rect.left, 0)
            self.assertLessEqual(rect.bottom, rows)
            self.assertLessEqual(rect.right, cols)
            self.assertFalse(rect.is_empty)
        self.assertEqual(stored[-1], full)

    def test_back_project_partial_strip_clips_out_of_bounds(self):
        chain = two_layer_chain()
        analyses = analyze_chain(chain)
        # 只取首行输出，推回会触到上/左填充（负坐标），必须被裁剪。
        reads, stored = back_project(analyses, Rect(0, 0, 1, 3))
        self.assertLess(reads[0].top, 0)  # 原始读取确实越界
        self.assertGreaterEqual(stored[0].top, 0)  # 驻留矩形被裁进网格
        self.assertGreaterEqual(stored[0].left, 0)
        # 裁剪后面积不大于原始读取面积
        for raw, kept in zip(reads, stored):
            self.assertLessEqual(kept.area, raw.area)

    def test_back_project_last_row_uses_padding_zeros(self):
        chain = two_layer_chain()
        analyses = analyze_chain(chain)
        last = analyses[-1].output_rows - 1
        reads, stored = back_project(
            analyses, Rect(last, 0, last + 1, analyses[-1].output_cols)
        )
        # 层1 左填充使原始读取左边界为负，裁剪后驻留矩形从列 0 开始；
        # 行方向读取恰好停在输入网格底部（底边界 7）。
        self.assertLess(reads[1].left, 0)
        self.assertEqual(stored[1].left, 0)
        self.assertEqual(stored[1].bottom, 7)
        self.assertLessEqual(reads[1].bottom, 7)

    def test_peak_pair_cells_is_max_adjacent_sum(self):
        rects = [Rect(0, 0, 2, 3), Rect(0, 0, 4, 5), Rect(0, 0, 1, 2)]
        # 相邻对：6+20=26, 20+2=22 -> 峰值 26
        self.assertEqual(peak_pair_cells(rects), 26)

    def test_empty_output_back_projects_to_empty(self):
        chain = two_layer_chain()
        analyses = analyze_chain(chain)
        reads, stored = back_project(analyses, EMPTY)
        self.assertTrue(all(r.is_empty for r in reads))
        self.assertTrue(all(s.is_empty for s in stored))


if __name__ == "__main__":
    unittest.main()
