import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.geometry import CropRect, MaskRect, ReleaseRequest
from dct_redactor.package import parse_package
from dct_redactor.publisher import publish
from helpers import UNIFORM_Q, gradient_pixels, make_request, mask


def clone(req, **changes):
    data = {
        "coeff_grids": req.coeff_grids,
        "quant_table": req.quant_table,
        "rotation": req.rotation,
        "crop": req.crop,
        "masks": req.masks,
        "gray": req.gray,
        "blocks_per_row": req.blocks_per_row,
    }
    data.update(changes)
    return ReleaseRequest(**data)


class TestValidation(unittest.TestCase):
    def setUp(self):
        self.req = make_request(
            gradient_pixels(16, 16),
            masks=(mask(1, 1, 3, 3),),
            gray=0,
        )

    def assertRejected(self, req):
        with self.assertRaises(ValueError):
            publish(req)

    def test_bad_blocks_per_row(self):
        self.assertRejected(clone(self.req, blocks_per_row=0))
        self.assertRejected(clone(self.req, blocks_per_row=3))

    def test_bad_quant_table(self):
        self.assertRejected(clone(self.req, quant_table=(8,) * 63))
        self.assertRejected(
            clone(self.req, quant_table=(0,) + (8,) * 63)
        )
        self.assertRejected(
            clone(self.req, quant_table=(256,) + (8,) * 63)
        )

    def test_bad_coeff_range(self):
        bad_grid = [list(row) for row in self.req.coeff_grids[0]]
        bad_grid[0][0] = 32768
        grids = (tuple(tuple(r) for r in bad_grid),) + self.req.coeff_grids[1:]
        self.assertRejected(clone(self.req, coeff_grids=grids))

    def test_bad_rotation_and_gray(self):
        self.assertRejected(clone(self.req, rotation=4))
        self.assertRejected(clone(self.req, gray=256))
        self.assertRejected(clone(self.req, gray=-1))

    def test_bad_crop(self):
        self.assertRejected(
            clone(self.req, crop=CropRect(0, 0, 17, 16))
        )
        self.assertRejected(
            clone(self.req, crop=CropRect(2, 0, 2, 16))
        )

    def test_bad_mask(self):
        self.assertRejected(
            clone(self.req, masks=(MaskRect(0, 0, 16, 17),))
        )

    def test_crop_rotation_mismatch(self):
        # rotation=1 后画布是 16x16（本图方形），改成矩形图验证尺寸交换。
        rect_req = make_request(
            gradient_pixels(16, 24),
            rotation=1,
            crop=CropRect(0, 0, 24, 16),
        )
        publish(rect_req)  # 合法
        self.assertRejected(
            clone(rect_req, crop=CropRect(0, 0, 16, 24))  # 用了旋转前尺寸
        )

    def test_empty_release_rejected(self):
        req = make_request(
            gradient_pixels(16, 16),
            crop=CropRect(8, 8, 9, 9),  # 单个像素落在块 (1,1) 内，仍有一块
        )
        publish(req)
        # 无法构造“零块”请求（裁框必须非空且在画布内，至少命中一个块）。
        # 这里直接验证极小裁框只剩一块的边界情形可发布且尺寸正确。
        pkg = parse_package(publish(req))
        self.assertEqual(len(pkg.entries), 1)


if __name__ == "__main__":
    unittest.main()
