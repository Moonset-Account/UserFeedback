"""题面边界补充测试：空保密区、全图保密、重叠区域、规格别名、tuple 输入、shim。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grayscale_preview import (  # noqa: E402
    FilterOp,
    Rect,
    SampleOp,
    run_spec,
    preview_image,
)


class EdgeCaseTests(unittest.TestCase):
    def test_no_secret_regions_means_no_cover(self):
        image = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
        # 2x2 加权和核（锚点默认 (1,1)）+ 步长 2 取样；手算取样点为
        # F(0,0)=4, F(0,2)=10, F(2,0)=22, F(2,2)=28。
        chain = [
            FilterOp([[1, 1], [1, 1]], normalize=False),
            SampleOp(step_y=2, step_x=2),
        ]
        result = preview_image(image, [], chain, mask_gray=0)
        self.assertTrue(all(not any(row) for row in result.mask))
        self.assertEqual(result.cover_rects, ())
        self.assertEqual(result.cover_spans, [])
        self.assertEqual(result.pixels, [[4, 10], [22, 28]])
        self.assertEqual(result.pixels, result.final_values)

    def test_whole_image_secret_replaces_everything(self):
        image = [[1, 2], [3, 4]]
        result = preview_image(
            image, [Rect(0, 0, 2, 2)], [SampleOp(step_y=1, step_x=1)], mask_gray=200
        )
        self.assertEqual(result.pixels, [[200, 200], [200, 200]])
        self.assertTrue(all(all(row) for row in result.mask))
        self.assertEqual(list(result.cover_rects), [Rect(0, 0, 2, 2)])
        self.assertEqual(result.cover_spans, [(0, 0, 2), (1, 0, 2)])

    def test_overlapping_secret_regions_union(self):
        result = preview_image(
            [[0] * 3 for _ in range(3)],
            [Rect(0, 0, 2, 2), Rect(1, 1, 3, 3)],
            [],
            mask_gray=128,
        )
        self.assertEqual(
            result.mask,
            [
                [True, True, False],
                [True, True, True],
                [False, True, True],
            ],
        )

    def test_tuple_input_and_default_mask_gray(self):
        result = preview_image(((1, 2), (3, 4)), [Rect(0, 0, 1, 1)])
        self.assertEqual(result.mask_gray, 128)
        self.assertEqual(result.pixels, [[128, 2], [3, 4]])

    def test_spec_alias_keys(self):
        spec = {
            "image": [[0, 1], [2, 3]],
            "forbidden_regions": [{"y0": 0, "x0": 0, "y1": 1, "x1": 1}],
            "operations": [{"op": "sample", "step": 1}],
        }
        result = run_spec(spec)
        self.assertEqual(result.pixels, [[128, 1], [2, 3]])
        self.assertEqual(result.mask, [[True, False], [False, False]])

    def test_top_level_previewer_shim(self):
        import previewer  # noqa: F401  （ROOT 已插入 sys.path）

        self.assertIs(previewer.preview_image, previewer.build_preview)
        result = previewer.preview_image([[5]], [], [])
        self.assertEqual(result.pixels, [[5]])
        self.assertEqual(result.mask, [[False]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
