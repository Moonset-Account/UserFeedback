"""题面样例：连跨两层步长、最后一带不足整带高，且逐输出对齐整图执行。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest

from tileconv import (
    analyze_chain,
    diff_outputs,
    plan_strips,
    run_full,
    run_tiled,
)

from scripts.sample_run import (
    INPUT_COLS,
    INPUT_ROWS,
    OUTPUT_COLS,
    OUTPUT_ROWS,
    SCRATCH_BUDGET,
    build_chain,
    build_image,
    enumerate_partitions,
)


class TestSampleScenario(unittest.TestCase):
    def setUp(self):
        self.chain = build_chain()
        self.image = build_image()
        self.analyses = analyze_chain(self.chain)

    def test_chain_dims_two_strided_layers(self):
        dims = [(a.input_rows, a.input_cols, a.output_rows, a.output_cols)
                for a in self.analyses]
        # 17x9 -> 6x2 -> 5x3，两层步长均为 2。
        self.assertEqual(dims[0][:2], (INPUT_ROWS, INPUT_COLS))
        self.assertEqual(dims[0][2:], (6, 2))
        self.assertEqual(dims[1][2:], (OUTPUT_ROWS, OUTPUT_COLS))
        self.assertTrue(all(a.spec.stride_rows == 2 for a in self.analyses))

    def test_optimal_partition_is_2_2_1_with_short_final_strip(self):
        table = enumerate_partitions(self.chain)
        feasible = [row for row in table if row[1] <= SCRATCH_BUDGET]
        best_image_total = feasible[0][2]
        best_with_min_strips = next(
            row for row in feasible
            if row[2] == best_image_total
        )
        self.assertEqual(best_with_min_strips[0], (2, 2, 1))

        plan = plan_strips(self.chain, SCRATCH_BUDGET)
        self.assertEqual(plan.strip_heights, (2, 2, 1))
        # 最后一带高度 1，严格小于前面的整带高度 2。
        self.assertEqual(plan.strip_heights[-1], 1)
        self.assertLess(plan.strip_heights[-1], plan.strip_heights[0])
        for strip in plan.strips:
            self.assertLessEqual(strip.peak_pair_cells, SCRATCH_BUDGET)

    def test_read_ranges_are_exact_and_zeros_on_demand(self):
        plan = plan_strips(self.chain, SCRATCH_BUDGET)
        strip0 = plan.strips[0]
        # 条带0 在层1输入侧的读取整体落在上填充区（底边界恰为 0），
        # 因而实际驻留矩形为空，全部输入按需提供零。
        self.assertTrue(strip0.stored_rects[1].is_empty)
        self.assertEqual(strip0.read_rects[1].bottom, 0)
        self.assertLess(strip0.read_rects[1].top, 0)
        # 条带2（短末带）只高 1 行；其原图读取在列方向越出网格（右边界
        # 大于原图宽度），裁剪后驻留矩形停在网格右边界，越界列按需补零。
        strip2 = plan.strips[2]
        self.assertEqual(strip2.output_rect.height, 1)
        self.assertGreater(strip2.read_rects[0].right, INPUT_COLS)
        self.assertEqual(strip2.stored_rects[0].right, INPUT_COLS)
        # 原始读取矩形与裁剪后驻留矩形不同，证明确有越界补零。
        self.assertNotEqual(strip2.read_rects[0], strip2.stored_rects[0])

    def test_tiled_output_matches_full_every_point(self):
        reference = run_full(self.chain, self.image)
        result = run_tiled(self.chain, self.image, SCRATCH_BUDGET)
        self.assertEqual(diff_outputs(reference, result.output), [])
        self.assertEqual(
            len(result.output), OUTPUT_ROWS * OUTPUT_COLS
        )
        # 重复读取账目自洽。
        self.assertEqual(
            result.plan.repeated_image_reads,
            result.plan.image_read_total - result.plan.image_read_union,
        )
        self.assertEqual(result.plan.repeated_image_reads, 81)


if __name__ == "__main__":
    unittest.main()
