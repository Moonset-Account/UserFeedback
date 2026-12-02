import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.coding import block_status, decode_block_to_pixels
from dct_redactor.geometry import CropRect
from dct_redactor.package import parse_package, render_public
from dct_redactor.publisher import build_package, publish
from helpers import MIXED_Q, gradient_pixels, make_request, mask


def expected_public_pixels(req):
    """独立于 package 渲染实现的参考渲染。

    先按发布规则在本地重算每个块的处置（kept 用原系数、reencoded 走
    解码->置灰->同规则重编码->再解码），再按几何变换放置并应用遮盖。
    """
    from dct_redactor.coding import block_status, reencode_block
    from dct_redactor.package import _source_to_display

    width, height = req.source_width, req.source_height
    cw, ch = (
        (width, height) if req.rotation % 2 == 0 else (height, width)
    )
    canvas = [[None] * cw for _ in range(ch)]
    bpr = req.blocks_per_row
    for bi, grid in enumerate(req.coeff_grids):
        status, public_grid = block_status(req, bi)
        if status == "omitted":
            continue
        if status == "kept":
            chosen = grid
        else:
            chosen = reencode_block(req, bi, public_grid)
        px = decode_block_to_pixels(chosen, req.quant_table)
        bc, br = bi % bpr, bi // bpr
        for ly in range(8):
            for lx in range(8):
                sx, sy = bc * 8 + lx, br * 8 + ly
                dx, dy = _source_to_display(sx, sy, width, height, req.rotation)
                canvas[dy][dx] = px[ly][lx]

    out = []
    for py in range(req.crop.height):
        row = []
        dy = req.crop.y0 + py
        for px in range(req.crop.width):
            dx = req.crop.x0 + px
            value = canvas[dy][dx]
            if any(m.contains(px, py) for m in req.masks):
                value = req.gray
            row.append(value)
        out.append(row)
    return out


def reconstructed_source_pixels(req):
    """整幅源图按块解码重建后的像素（量化有损版本）。"""
    width, height = req.source_width, req.source_height
    bpr = req.blocks_per_row
    src = [[0] * width for _ in range(height)]
    for bi, grid in enumerate(req.coeff_grids):
        bc, br = bi % bpr, bi // bpr
        px = decode_block_to_pixels(grid, req.quant_table)
        for ly in range(8):
            for lx in range(8):
                src[br * 8 + ly][bc * 8 + lx] = px[ly][lx]
    return src


class TestPublisherBasic(unittest.TestCase):
    def test_full_frame_no_mask_keeps_every_block_byte_identical(self):
        pixels = gradient_pixels(24, 16)
        req = make_request(pixels, quant_table=MIXED_Q)
        pkg = build_package(req)
        self.assertEqual(len(pkg.entries), 6)
        self.assertTrue(all(e.kept for e in pkg.entries))
        for e in pkg.entries:
            self.assertEqual(e.coeffs, req.coeff_grids[e.source_index])
        rendered = render_public(parse_package(publish(req)))
        # 输入系数量化有损，全保留时渲染结果等于逐块解码重建的源图。
        self.assertEqual(rendered, reconstructed_source_pixels(req))

    def test_mask_inside_single_block_reencodes_only_that_block(self):
        pixels = gradient_pixels(16, 16, seed=2)
        req = make_request(pixels, masks=(mask(2, 3, 6, 7),), gray=0)
        pkg = build_package(req)
        self.assertEqual(len(pkg.entries), 4)
        kept = [e.source_index for e in pkg.entries if e.kept]
        redone = [e.source_index for e in pkg.entries if not e.kept]
        # 遮盖 (2,3)-(6,7) 完全落在左上块（索引 0）内。
        self.assertEqual(kept, [1, 2, 3])
        self.assertEqual(redone, [0])
        rendered = render_public(parse_package(publish(req)))
        self.assertEqual(rendered, expected_public_pixels(req))
        # 遮盖格确实是指定灰度。
        for y in range(3, 7):
            for x in range(2, 6):
                self.assertEqual(rendered[y][x], 0)

    def test_mask_crossing_block_boundary(self):
        pixels = gradient_pixels(24, 16, seed=3)
        req = make_request(pixels, masks=(mask(6, 6, 18, 10),), gray=255)
        pkg = build_package(req)
        redone = sorted(
            e.source_index for e in pkg.entries if not e.kept
        )
        # 覆盖块列 0..2 与块行 0..1 中 x 范围 [6,18)、y 范围 [6,10) 涉及的块。
        self.assertEqual(redone, [0, 1, 2, 3, 4, 5])
        rendered = render_public(parse_package(publish(req)))
        self.assertEqual(rendered, expected_public_pixels(req))

    def test_crop_non_multiple_of_eight(self):
        pixels = gradient_pixels(24, 24, seed=4)
        crop = CropRect(3, 5, 19, 20)  # 宽 16、高 15，切碎多列块
        req = make_request(pixels, crop=crop, gray=128)
        pkg = build_package(req)
        rendered = render_public(parse_package(publish(req)))
        self.assertEqual((len(rendered[0]), len(rendered)), (16, 15))
        self.assertEqual(rendered, expected_public_pixels(req))
        # 没有整块被省略：裁框在 24x24 内部，每个块至少露出一格。
        self.assertEqual(len(pkg.entries), 9)
        # 裁框边缘不与 8 像素网格对齐，至少存在被边缘切碎而重编码的块；
        # 同时几何上可能仍有内部块完整落在裁框内而原样保留。
        self.assertTrue(any(not e.kept for e in pkg.entries))
        kept_indices = [e.source_index for e in pkg.entries if e.kept]
        redone_indices = [e.source_index for e in pkg.entries if not e.kept]
        self.assertTrue(redone_indices)
        # 所有保留块的系数必须与输入逐字节一致。
        for e in pkg.entries:
            if e.kept:
                self.assertEqual(e.coeffs, req.coeff_grids[e.source_index])
        self.assertEqual(set(kept_indices) | set(redone_indices), set(range(9)))

    def test_fully_masked_block_is_omitted(self):
        pixels = gradient_pixels(16, 16, seed=9)
        # 遮盖左上整块：该块没有任何可公开格子，按题面整块省略。
        req = make_request(pixels, masks=(mask(0, 0, 8, 8),), gray=99)
        pkg = build_package(req)
        self.assertEqual(
            sorted(e.source_index for e in pkg.entries), [1, 2, 3]
        )
        self.assertTrue(all(e.kept for e in pkg.entries))
        rendered = render_public(parse_package(publish(req)))
        # 接收方在省略块对应的公开区域填公开灰度。
        for y in range(8):
            for x in range(8):
                self.assertEqual(rendered[y][x], 99)
        self.assertEqual(rendered, expected_public_pixels(req))

    def test_block_boundary_mask_aligns_exactly_to_block(self):
        pixels = gradient_pixels(16, 16, seed=8)
        # 遮盖左半区（两个整块），这两块整体不可见而被省略。
        req = make_request(pixels, masks=(mask(0, 0, 8, 16),), gray=99)
        pkg = build_package(req)
        self.assertEqual(
            sorted(e.source_index for e in pkg.entries), [1, 3]
        )
        self.assertTrue(all(e.kept for e in pkg.entries))
        rendered = render_public(parse_package(publish(req)))
        self.assertEqual(rendered, expected_public_pixels(req))

    def test_crop_omits_whole_blocks(self):
        pixels = gradient_pixels(24, 16, seed=5)
        crop = CropRect(0, 0, 8, 16)  # 只保留第一列块
        req = make_request(pixels, crop=crop, gray=0)
        pkg = build_package(req)
        self.assertEqual([e.source_index for e in pkg.entries], [0, 3])
        rendered = render_public(parse_package(publish(req)))
        self.assertEqual((len(rendered[0]), len(rendered)), (8, 16))

    def test_rotation_with_crop_and_mask(self):
        pixels = gradient_pixels(16, 24, seed=6)
        for rotation in range(4):
            cw, ch = (16, 24) if rotation % 2 == 0 else (24, 16)
            crop = CropRect(2, 1, cw - 3, ch - 2)
            req = make_request(
                pixels,
                rotation=rotation,
                crop=crop,
                masks=(mask(1, 2, 7, 9),),
                gray=42,
            )
            data = publish(req)
            pkg = parse_package(data)
            self.assertEqual(pkg.rotation, rotation)
            rendered = render_public(pkg)
            self.assertEqual(
                (len(rendered[0]), len(rendered)),
                (crop.width, crop.height),
            )
            self.assertEqual(rendered, expected_public_pixels(req))

    def test_all_gray_values_extremes(self):
        pixels = gradient_pixels(16, 16, seed=7)
        for gray in (0, 1, 128, 254, 255):
            req = make_request(pixels, masks=(mask(0, 0, 16, 1),), gray=gray)
            rendered = render_public(parse_package(publish(req)))
            self.assertTrue(all(v == gray for v in rendered[0]))
            self.assertEqual(rendered, expected_public_pixels(req))


if __name__ == "__main__":
    unittest.main()
