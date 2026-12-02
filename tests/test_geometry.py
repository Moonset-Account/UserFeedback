import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.geometry import (
    CropRect,
    MaskRect,
    map_display_to_source,
    rotated_size,
)
from dct_redactor.package import _source_to_display


class TestGeometry(unittest.TestCase):
    def test_rotated_sizes(self):
        self.assertEqual(rotated_size(16, 24, 0), (16, 24))
        self.assertEqual(rotated_size(16, 24, 1), (24, 16))
        self.assertEqual(rotated_size(16, 24, 2), (16, 24))
        self.assertEqual(rotated_size(16, 24, 3), (24, 16))

    def test_source_display_roundtrip_all_rotations(self):
        width, height = 16, 24
        for rotation in range(4):
            cw, ch = rotated_size(width, height, rotation)
            for sx in range(width):
                for sy in range(height):
                    dx, dy = _source_to_display(sx, sy, width, height, rotation)
                    self.assertTrue(0 <= dx < cw and 0 <= dy < ch)
                    back = map_display_to_source(dx, dy, width, height, rotation)
                    self.assertEqual(back, (sx, sy))

    def test_rotation_90_is_bijection_on_canvas(self):
        width, height = 8, 16
        seen = set()
        for sx in range(width):
            for sy in range(height):
                dx, dy = _source_to_display(sx, sy, width, height, 1)
                seen.add((dx, dy))
        self.assertEqual(len(seen), width * height)

    def test_crop_validation(self):
        CropRect(0, 0, 8, 8).validate(8, 8)
        with self.assertRaises(ValueError):
            CropRect(2, 0, 2, 8).validate(8, 8)  # 空宽度
        with self.assertRaises(ValueError):
            CropRect(0, 0, 9, 8).validate(8, 8)  # 越界
        with self.assertRaises(ValueError):
            CropRect(-1, 0, 8, 8).validate(8, 8)

    def test_mask_validation(self):
        MaskRect(1, 1, 5, 5).validate(8, 8)
        with self.assertRaises(ValueError):
            MaskRect(0, 0, 9, 4).validate(8, 8)

    def test_rect_contains_half_open(self):
        rect = CropRect(2, 3, 6, 7)
        self.assertTrue(rect.contains(2, 3))
        self.assertFalse(rect.contains(6, 7))  # 上界排除
        self.assertFalse(rect.contains(1, 4))


if __name__ == "__main__":
    unittest.main()
