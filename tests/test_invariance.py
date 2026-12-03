"""题面核心性质：保密部分全部换值后，公开像素与遮盖范围必须一致。

覆盖：
1. 标准链路场景下，两组不同保密取值的完整导出阵列、掩码、每级痕迹一致；
2. 保密值换成越界（远超 0..255）整数仍然一致，证明跟踪基于结构依赖而非数值；
3. 公开区域的无关细节（一个独立标记像素）在链路后仍可见且未被遮盖；
4. 确定性：同一规格重复运行结果相同。
"""

import copy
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
    Rect,
    SampleOp,
    preview_image,
)


def change_all_secret_values(image, regions, transform):
    """返回新阵列：把每个源坐标保密格的值替换为 transform(原值,y,x)。"""
    result = [row[:] for row in image]
    for region in regions:
        for y in range(region.y0, region.y1):
            for x in range(region.x0, region.x1):
                result[y][x] = transform(result[y][x], y, x)
    return result


class SecretValueInvarianceTests(unittest.TestCase):
    def canonical_scene(self):
        image = [[10 * y + x for x in range(6)] for y in range(6)]
        regions = [Rect(0, 0, 2, 2)]
        chain = [
            CropOp(1, 1, 5, 5),
            MirrorOp("horizontal"),
            FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]]),
            SampleOp(2, 2, 0, 0),
        ]
        return image, regions, chain

    def test_changed_secret_values_keep_public_pixels_and_mask(self):
        image, regions, chain = self.canonical_scene()
        run_a = preview_image(image, regions, chain, mask_gray=128)

        # 版本 B：保密值整体做无不动点的 8 位循环置换。
        image_b = change_all_secret_values(
            image, regions, lambda v, y, x: (v + 128) % 256
        )
        run_b = preview_image(image_b, regions, chain, mask_gray=128)

        # 题面明确要求：公开像素与遮盖范围一致。这里更强：导出阵列整体一致，
        # 因为受影响位置统一替换为同一固定灰阶。
        self.assertEqual(run_a.mask, run_b.mask)
        self.assertEqual(run_a.pixels, run_b.pixels)
        self.assertEqual(run_a.cover_spans, run_b.cover_spans)
        self.assertEqual(
            [r.to_dict() for r in run_a.cover_rects],
            [r.to_dict() for r in run_b.cover_rects],
        )
        # 每一级的影响标记都一致（影响跟踪不依赖保密取值）
        self.assertEqual(
            [stage.affected_mask for stage in run_a.stages],
            [stage.affected_mask for stage in run_b.stages],
        )
        # 未受影响的最终级计算值也必须与保密取值无关
        for y in range(run_a.height):
            for x in range(run_a.width):
                if not run_a.mask[y][x]:
                    self.assertEqual(
                        run_a.final_values[y][x], run_b.final_values[y][x]
                    )

    def test_extreme_secret_values_also_invariant(self):
        image, regions, chain = self.canonical_scene()
        run_a = preview_image(image, regions, chain, mask_gray=64)

        # 版本 C：保密格换成与原值完全不同的大整数（超出常规灰阶范围）。
        image_c = change_all_secret_values(
            image, regions, lambda v, y, x: 900 + 13 * y + 7 * x
        )
        run_c = preview_image(image_c, regions, chain, mask_gray=64)

        self.assertEqual(run_a.mask, run_c.mask)
        self.assertEqual(run_a.pixels, run_c.pixels)
        # 所有被遮盖格都是同一个固定灰阶
        for y, x in run_c.covered_cells:
            self.assertEqual(run_c.pixels[y][x], 64)

    def test_public_unrelated_detail_remains_visible(self):
        """独立公开标记 (5,5)=77 经过整链后必须仍以非灰阶非零值可见。"""
        image = [[0] * 6 for _ in range(6)]
        image[5][5] = 77  # 与保密区 (0,0,2,2) 完全无关的公开细节
        for y in range(2):
            for x in range(2):
                image[y][x] = 100 + 10 * y + x
        regions = [Rect(0, 0, 2, 2)]
        chain = [
            CropOp(0, 0, 6, 6),
            MirrorOp("horizontal"),
            FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]]),
            SampleOp(2, 2, 0, 0),
        ]
        result = preview_image(image, regions, chain, mask_gray=128)

        self.assertEqual(
            result.pixels,
            [[0, 0, 128], [0, 0, 128], [17, 0, 0]],
        )
        marker_y, marker_x = 2, 0  # 标记经镜像/滤波/隔点后的最终位置
        self.assertFalse(result.mask[marker_y][marker_x])
        self.assertNotEqual(result.pixels[marker_y][marker_x], result.mask_gray)
        self.assertGreater(result.pixels[marker_y][marker_x], 0)

        # 换保密值后该公开细节逐字节不变
        changed = change_all_secret_values(
            image, regions, lambda v, y, x: 250 - v
        )
        result2 = preview_image(changed, regions, chain, mask_gray=128)
        self.assertEqual(result.pixels[marker_y][marker_x],
                         result2.pixels[marker_y][marker_x])

    def test_deterministic_repeat_runs(self):
        image, regions, chain = self.canonical_scene()
        first = preview_image(image, regions, chain)
        second = preview_image(copy.deepcopy(image), regions, copy.deepcopy(chain))
        self.assertEqual(first.pixels, second.pixels)
        self.assertEqual(first.mask, second.mask)
        self.assertEqual(first.to_json(), second.to_json())


if __name__ == "__main__":
    unittest.main(verbosity=2)
