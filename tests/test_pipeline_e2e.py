"""端到端：裁切→镜像→带权滤波→隔点取样 标准链路的精确断言。

场景为 6x6 合成图，像素值 ``10*y+x``；源坐标保密区为左上角 2x2。
链路参数与所有中间值均由手工核算并在测试中固化。
"""

import json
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
from grayscale_preview.engine import extract_cover_rects  # noqa: E402

MASK_GRAY = 128


def make_scene():
    image = [[10 * y + x for x in range(6)] for y in range(6)]
    secret = [Rect(0, 0, 2, 2)]  # 源坐标左上 2x2
    chain = [
        CropOp(1, 1, 5, 5),            # -> 4x4，仅源 (1,1) 留在裁切结果的 (0,0)
        MirrorOp("horizontal"),        # 保密影响 (0,0) -> (0,3)
        FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]]),  # clamp 后扩散为 2x2 块
        SampleOp(step_y=2, step_x=2),  # 取索引 0,2
    ]
    return image, secret, chain


class CanonicalChainTests(unittest.TestCase):
    def setUp(self):
        image, secret, chain = make_scene()
        self.result = preview_image(image, secret, chain, mask_gray=MASK_GRAY)

    def test_final_sizes(self):
        self.assertEqual((self.result.height, self.result.width), (2, 2))

    def test_exported_pixels_hand_computed(self):
        # 滤波后在取样点 (0,0),(0,2),(2,0),(2,2) 的值分别为 17,15,34,32；
        # 其中 (0,2) 依赖保密像素，导出时替换为固定灰阶 128。
        self.assertEqual(
            self.result.pixels,
            [
                [17, MASK_GRAY],
                [34, 32],
            ],
        )

    def test_final_mask_and_ranges(self):
        self.assertEqual(
            self.result.mask,
            [
                [False, True],
                [False, False],
            ],
        )
        self.assertEqual(self.result.covered_cells, [(0, 1)])
        self.assertEqual(self.result.cover_spans, [(0, 1, 2)])
        self.assertEqual(
            list(self.result.cover_rects),
            [Rect(0, 1, 1, 2)],
        )

    def test_every_stage_marks_impact_in_its_own_coordinates(self):
        traces = self.result.stages
        self.assertEqual([t.op for t in traces],
                         ["crop", "mirror", "filter", "sample"])
        self.assertEqual(
            [(t.in_size, t.out_size) for t in traces],
            [((6, 6), (4, 4)), ((4, 4), (4, 4)),
             ((4, 4), (4, 4)), ((4, 4), (2, 2))],
        )
        self.assertEqual(traces[0].affected_cells, [(0, 0)])
        self.assertEqual(traces[1].affected_cells, [(0, 3)])
        self.assertEqual(
            traces[2].affected_cells,
            [(0, 2), (0, 3), (1, 2), (1, 3)],
        )
        self.assertEqual(traces[3].affected_cells, [(0, 1)])
        # 每级掩码尺寸与其输出尺寸一致
        for trace in traces:
            self.assertEqual(len(trace.affected_mask), trace.out_size[0])
            self.assertTrue(
                all(len(row) == trace.out_size[1] for row in trace.affected_mask)
            )

    def test_masked_cells_all_fixed_gray_and_public_cells_unchanged(self):
        for y in range(self.result.height):
            for x in range(self.result.width):
                if self.result.mask[y][x]:
                    self.assertEqual(self.result.pixels[y][x], MASK_GRAY)
                else:
                    self.assertEqual(
                        self.result.pixels[y][x],
                        self.result.final_values[y][x],
                    )

    def test_dict_and_json_export_roundtrip(self):
        data = self.result.to_dict()
        self.assertEqual(data["pixels"], self.result.pixels)
        self.assertEqual(data["mask"], self.result.mask)
        self.assertEqual(data["mask_gray"], MASK_GRAY)
        self.assertEqual(len(data["stages"]), 4)
        # JSON 可序列化且可还原
        text = self.result.to_json()
        restored = json.loads(text)
        self.assertEqual(restored["pixels"], self.result.pixels)
        self.assertEqual(restored["cover_spans"], [{"y": 0, "x0": 1, "x1": 2}])
        self.assertEqual(
            restored["cover_rects"][0],
            {"y0": 0, "x0": 1, "y1": 1, "x1": 2,
             "y": 0, "x": 1, "height": 1, "width": 1},
        )
        # 阶段序列化包含完整掩码与跨度
        stage2 = restored["stages"][2]
        self.assertEqual(stage2["affected_spans"],
                         [{"y": 0, "x0": 2, "x1": 4},
                          {"y": 1, "x0": 2, "x1": 4}])


class CoverRectExtractionTests(unittest.TestCase):
    def assert_exact_cover(self, mask):
        rects = extract_cover_rects(mask)
        height = len(mask)
        width = len(mask[0]) if height else 0
        covered = [[False] * width for _ in range(height)]
        for rect in rects:
            for y in range(rect.y0, rect.y1):
                for x in range(rect.x0, rect.x1):
                    self.assertFalse(covered[y][x], "覆盖矩形两两不应相交")
                    self.assertTrue(mask[y][x])
                    covered[y][x] = True
        self.assertEqual(covered, [row[:] for row in mask])

    def test_shapes(self):
        self.assert_exact_cover([[False]])
        self.assert_exact_cover([[True]])
        self.assert_exact_cover([[True, True, True], [True, True, True]])
        # L 形
        self.assert_exact_cover([[True, False], [True, True]])
        # 棋盘格
        self.assert_exact_cover([
            [True, False, True],
            [False, True, False],
            [True, False, True],
        ])
        # 散布游程
        self.assert_exact_cover([
            [True, True, False, True],
            [False, False, True, True],
            [True, False, False, False],
        ])


class EmptyChainTests(unittest.TestCase):
    def test_empty_chain_is_passthrough_with_secret_mask(self):
        image = [[1, 2], [3, 4]]
        result = preview_image(image, [Rect(0, 0, 1, 1)], [], mask_gray=0)
        self.assertEqual(result.pixels, [[0, 2], [3, 4]])
        self.assertEqual(result.mask, [[True, False], [False, False]])
        self.assertEqual(result.stages, [])
        self.assertEqual(result.cover_spans, [(0, 0, 1)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
