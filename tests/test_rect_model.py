"""Rect 与操作规格解析、参数校验的测试。"""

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
    parse_chain,
    parse_operation,
)


class RectTests(unittest.TestCase):
    def test_half_open_geometry(self):
        rect = Rect(1, 2, 4, 6)
        self.assertEqual((rect.height, rect.width), (3, 4))
        self.assertTrue(rect.contains(1, 2))
        self.assertTrue(rect.contains(3, 5))
        self.assertFalse(rect.contains(4, 6))  # 右端点不属于半开区间
        self.assertFalse(rect.contains(0, 2))

    def test_coerce_supported_forms(self):
        self.assertEqual(Rect.coerce(Rect(1, 2, 4, 6)), Rect(1, 2, 4, 6))
        self.assertEqual(Rect.coerce([1, 2, 4, 6]), Rect(1, 2, 4, 6))
        self.assertEqual(
            Rect.coerce((1, 2, 4, 6)), Rect(1, 2, 4, 6)
        )
        self.assertEqual(
            Rect.coerce({"y0": 1, "x0": 2, "y1": 4, "x1": 6}),
            Rect(1, 2, 4, 6),
        )
        self.assertEqual(
            Rect.coerce({"y": 1, "x": 2, "height": 3, "width": 4}),
            Rect(1, 2, 4, 6),
        )
        self.assertEqual(
            Rect.coerce({"top": 1, "left": 2, "bottom": 4, "right": 6}),
            Rect(1, 2, 4, 6),
        )

    def test_invalid_rects(self):
        with self.assertRaises(ValueError):
            Rect(2, 0, 1, 3)  # y1 < y0
        with self.assertRaises(ValueError):
            Rect(-1, 0, 1, 2)
        with self.assertRaises(TypeError):
            Rect(0, 0, "1", 2)  # 非整数坐标
        with self.assertRaises(ValueError):
            Rect.coerce([1, 2, 3])
        with self.assertRaises(TypeError):
            Rect.coerce("not-a-rect")

    def test_bounds_check(self):
        Rect(0, 0, 3, 5).bounds_check(3, 5)  # 边界等于尺寸合法
        with self.assertRaises(ValueError):
            Rect(0, 0, 4, 5).bounds_check(3, 5)
        with self.assertRaises(ValueError):
            Rect(0, 0, 3, 6).bounds_check(3, 5)

    def test_to_dict_contains_both_conventions(self):
        data = Rect(2, 3, 5, 7).to_dict()
        self.assertEqual(
            {k: data[k] for k in ("y0", "x0", "y1", "x1")},
            {"y0": 2, "x0": 3, "y1": 5, "x1": 7},
        )
        self.assertEqual((data["y"], data["x"], data["height"], data["width"]),
                         (2, 3, 3, 4))


class ParseOperationTests(unittest.TestCase):
    def test_parse_passthrough_objects(self):
        op = CropOp(0, 0, 1, 1)
        self.assertIs(parse_operation(op), op)

    def test_parse_crop_forms(self):
        op = parse_operation({"op": "crop", "y0": 1, "x0": 2, "y1": 4, "x1": 6})
        self.assertIsInstance(op, CropOp)
        self.assertEqual((op.y0, op.x0, op.y1, op.x1), (1, 2, 4, 6))
        op2 = parse_operation(
            {"type": "裁切", "y": 1, "x": 2, "height": 3, "width": 4}
        )
        self.assertEqual((op2.y0, op2.x0, op2.y1, op2.x1), (1, 2, 4, 6))
        with self.assertRaises(ValueError):
            parse_operation({"op": "crop", "y0": 1, "x0": 1, "y1": 1, "x1": 3})

    def test_parse_mirror_aliases(self):
        for raw, canonical in [
            ("horizontal", "horizontal"),
            ("fliplr", "horizontal"),
            ("左右镜像", "horizontal"),
            ("vertical", "vertical"),
            ("flipud", "vertical"),
            ("上下", "vertical"),
            ("both", "both"),
            ("双向", "both"),
        ]:
            op = parse_operation({"op": "mirror", "axis": raw})
            self.assertEqual(op.canonical_axis(), canonical, raw)
        self.assertEqual(MirrorOp().canonical_axis(), "horizontal")
        with self.assertRaises(ValueError):
            MirrorOp("diagonal")

    def test_parse_filter_validation(self):
        op = parse_operation(
            {
                "op": "filter",
                "kernel": [[1, 2], [3, 0]],
                "normalize": False,
                "anchor": [0, 0],
            }
        )
        self.assertIsInstance(op, FilterOp)
        self.assertEqual(op.kernel, ((1, 2), (3, 0)))
        self.assertFalse(op.normalize)
        self.assertEqual(op.anchors(), (0, 0))

        with self.assertRaises(ValueError):
            FilterOp([[1, -1]])  # 负权重
        with self.assertRaises(TypeError):
            FilterOp([[1.5]])  # 非整数权重
        with self.assertRaises(ValueError):
            FilterOp([[1, 2], [3]])  # 行宽不一致
        with self.assertRaises(ValueError):
            FilterOp([])

    def test_parse_sample_forms(self):
        op = parse_operation({"op": "sample"})
        self.assertEqual((op.step_y, op.step_x, op.offset_y, op.offset_x),
                         (2, 2, 0, 0))
        op2 = parse_operation({"op": "sample", "step": [2, 3], "offset": [1, 0]})
        self.assertEqual((op2.step_y, op2.step_x, op2.offset_y, op2.offset_x),
                         (2, 3, 1, 0))
        with self.assertRaises(ValueError):
            SampleOp(step_y=0)
        with self.assertRaises(ValueError):
            SampleOp(offset_x=-1)

    def test_unknown_and_bad_chain(self):
        with self.assertRaises(ValueError):
            parse_operation({"op": "unknown-op"})
        with self.assertRaises(TypeError):
            parse_operation("crop")
        self.assertEqual(parse_chain(None), [])
        with self.assertRaises(TypeError):
            parse_chain("not-a-list")
        chain = parse_chain(
            [
                {"op": "crop", "y0": 0, "x0": 0, "y1": 2, "x1": 2},
                CropOp(0, 0, 1, 1),
            ]
        )
        self.assertEqual([op.kind for op in chain], ["crop", "crop"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
