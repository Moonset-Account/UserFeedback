"""执行器：单点卷积、整图执行、分块执行与独立参考实现交叉验证。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import unittest

from tileconv import (
    ChainSpec,
    Conv2DSpec,
    Rect,
    analyze_chain,
    diff_outputs,
    plan_strips,
    run_full,
    run_tiled,
)
from tileconv.planner import evaluate_strip

from tests._helpers import make_chain, make_image, reference_run_full


class TestFullVsReference(unittest.TestCase):
    def test_matches_independent_reference_on_random_chains(self):
        for seed in range(20):
            chain = make_chain(500 + seed)
            image = make_image(chain.input_rows, chain.input_cols, seed)
            expected = reference_run_full(chain, image)
            actual = run_full(chain, image)
            self.assertEqual(actual, expected, msg=f"seed={seed}")

    def test_asymmetric_padding_zeros_and_clip(self):
        spec = Conv2DSpec(
            weights=((10,),), stride_rows=1, stride_cols=1,
            dilation_rows=1, dilation_cols=1,
            pad_top=1, pad_bottom=1, pad_left=1, pad_right=1,
            bias=100, clip_min=0, clip_max=50,
        )
        chain = ChainSpec(2, 2, (spec,))
        image = {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 4}
        out = run_full(chain, image)
        # 角点落在填充区：仅 bias=100 -> 截断到 50。
        self.assertEqual(out[(0, 0)], 50)
        # 内部点：100 + 10*1 = 110 -> 截断 50；负值被抬到 0。
        self.assertEqual(out[(1, 1)], 50)


class TestTiledExecution(unittest.TestCase):
    def test_tiled_matches_full_pointwise_random(self):
        for seed in range(20):
            chain = make_chain(700 + seed)
            image = make_image(chain.input_rows, chain.input_cols, seed + 11)
            reference = run_full(chain, image)
            # 用偏紧预算强制多带切分。
            analyses = analyze_chain(chain)
            out_cols = analyses[-1].output_cols
            budget = max(
                evaluate_strip(
                    analyses, chain, 0, Rect(r, 0, r + 1, out_cols)
                ).peak_pair_cells
                for r in range(analyses[-1].output_rows)
            )
            result = run_tiled(chain, image, budget)
            self.assertEqual(diff_outputs(reference, result.output), [])
            self.assertEqual(len(result.output), len(reference))
            # 每个条带的驻留矩形都在预算内。
            for strip in result.plan.strips:
                self.assertLessEqual(strip.peak_pair_cells, budget)

    def test_tiled_only_materializes_stored_rects(self):
        chain = make_chain(800)
        image = make_image(chain.input_rows, chain.input_cols, 7)
        plan = plan_strips(chain, 10**9)
        result = run_tiled(chain, image, 10**9, plan=plan)
        # 拼接输出恰好是末层网格的全部点。
        analyses = analyze_chain(chain)
        expected_count = analyses[-1].output_rows * analyses[-1].output_cols
        self.assertEqual(len(result.output), expected_count)
        # 各条带输出互不重叠且并集为整幅输出。
        all_points = set()
        for partial in result.per_strip_outputs:
            self.assertTrue(all_points.isdisjoint(partial))
            all_points.update(partial)
        self.assertEqual(len(all_points), expected_count)

    def test_tiled_uses_on_demand_zeros_outside_grid(self):
        # 首层大填充：第一条带在中间层的驻留矩形为空，全靠按需零。
        from scripts.sample_run import (
            SCRATCH_BUDGET as SAMPLE_BUDGET,
            build_chain as build_sample_chain,
        )

        chain = build_sample_chain()
        image = make_image(chain.input_rows, chain.input_cols, 99)
        reference = run_full(chain, image)
        plan = plan_strips(chain, SAMPLE_BUDGET)
        result = run_tiled(chain, image, SAMPLE_BUDGET, plan=plan)
        self.assertEqual(diff_outputs(reference, result.output), [])
        # 第一条带在层1输入侧的驻留矩形为空（读取全在上填充区）。
        self.assertTrue(result.plan.strips[0].stored_rects[1].is_empty)


if __name__ == "__main__":
    unittest.main()
