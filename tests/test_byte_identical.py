import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.coding import decode_block_to_pixels
from dct_redactor.geometry import CropRect
from dct_redactor.package import parse_package, render_public
from dct_redactor.publisher import build_package, publish
from helpers import MIXED_Q, UNIFORM_Q, gradient_pixels, make_request, mask

# 粗量化表：步长大，整数像素重新编码后再解码的漂移概率低，
# 便于构造“公开格逐格相同、非公开格不同”的等效输入。
COARSE_Q = tuple([32] * 64)


class TestByteIdentical(unittest.TestCase):
    def _perturb_hidden_coeffs(self, req, rng, max_attempts: int = 200):
        """构造“获准解码像素相同、原样保留块相同”的第二份输入。

        发布管线对重编码块做：输入系数 -> 解码像素 D -> 非公开格置灰 ->
        重编码。要让 A、B 输出相同，只需两者置灰后的像素块逐格相同。
        B 的输入像素块这样构造：公开格逐格复制 A 的解码像素 D，非公开格
        填随机灰度，再编码为量化系数。随后显式校验 B 解码后公开格仍等于
        D；不满足就换随机数重试（粗量化下成功率约一半）。非公开格的二次
        量化差异在置灰时被统一覆盖，不影响外发包。
        """
        from dct_redactor.coding import (
            block_status,
            decode_block_to_pixels,
            encode_pixels,
        )

        targets = [
            bi
            for bi in range(len(req.coeff_grids))
            if block_status(req, bi)[0] == "reencoded"
        ]
        self.assertTrue(targets, "场景中至少要有一个重编码块")

        for _ in range(max_attempts):
            new_grids = [
                tuple(tuple(row) for row in grid) for grid in req.coeff_grids
            ]
            touched = 0
            for bi in targets:
                _, public_grid = block_status(req, bi)
                decoded = decode_block_to_pixels(
                    req.coeff_grids[bi], req.quant_table
                )
                crafted = [row[:] for row in decoded]
                for ly in range(8):
                    for lx in range(8):
                        if not public_grid[ly][lx]:
                            crafted[ly][lx] = rng.randint(0, 255)
                candidate = encode_pixels(crafted, req.quant_table)
                b_decoded = decode_block_to_pixels(
                    candidate, req.quant_table
                )
                public_ok = all(
                    b_decoded[ly][lx] == decoded[ly][lx]
                    for ly in range(8)
                    for lx in range(8)
                    if public_grid[ly][lx]
                )
                if not public_ok:
                    break
                if candidate != req.coeff_grids[bi]:
                    touched += 1
                new_grids[bi] = candidate
            else:
                if touched > 0:
                    return tuple(new_grids)
        self.fail("重试耗尽，未能构造出公开像素稳定的等效输入")

    @staticmethod
    def _status(req, bi):
        from dct_redactor.coding import block_status

        return block_status(req, bi)

    def test_equivalent_inputs_produce_identical_bytes(self):
        rng = random.Random(20261203)
        pixels = gradient_pixels(16, 16, seed=11)
        # 裁框只露左上角 1 个像素：仅块 0 发布，且块 0 只有 1 个公开格，
        # 其余 63 格全部不可公开。等效输入的构造空间最大。
        crop = CropRect(0, 0, 1, 1)
        req_a = make_request(
            pixels,
            quant_table=COARSE_Q,
            rotation=0,
            crop=crop,
            masks=(),
            gray=77,
        )
        perturbed = self._perturb_hidden_coeffs(req_a, rng)
        req_b = make_request(
            pixels,
            quant_table=COARSE_Q,
            rotation=0,
            crop=crop,
            masks=(),
            gray=77,
        )
        object.__setattr__(req_b, "coeff_grids", perturbed)

        pkg_a = build_package(req_a)
        pkg_b = build_package(req_b)

        # 该场景只有一个重编码块（无保留块），额外验证它确实被重编码。
        self.assertEqual(len(pkg_a.entries), 1)
        self.assertFalse(pkg_a.entries[0].kept)
        # 前置条件：两份输入确实不同（差异只藏在不可公开的格子里）。
        self.assertNotEqual(req_a.coeff_grids, req_b.coeff_grids)
        # 前置条件：获准公开的像素相同。
        self.assertEqual(
            render_public(parse_package(publish(req_a))),
            render_public(parse_package(publish(req_b))),
        )

        data_a = publish(req_a)
        data_b = publish(req_b)
        self.assertEqual(data_a, data_b)  # 逐字节相同，含目录与边缘块

    def test_equivalent_inputs_with_kept_and_reencoded_blocks(self):
        """同时含原样保留块与重编码块时，整包仍逐字节相同。"""
        rng = random.Random(77)
        pixels = gradient_pixels(16, 16, seed=19)
        # 裁框 (0,0)-(9,8)：块 0 完整落在裁框内 -> 原样保留；
        # 块 1 只露出 1 列（8 个公开格）。再用遮盖把这 8 格中的 7 格盖掉，
        # 使块 1 只剩 1 个公开格，等效输入空间充足。
        crop = CropRect(0, 0, 9, 8)
        masks = (mask(8, 1, 9, 8),)  # 公开版坐标：盖掉块 1 露出列的 y=1..7
        common = dict(
            quant_table=COARSE_Q, rotation=0, crop=crop, masks=masks, gray=5
        )
        req_a = make_request(pixels, **common)
        perturbed = self._perturb_hidden_coeffs(req_a, rng)
        req_b = make_request(pixels, **common)
        object.__setattr__(req_b, "coeff_grids", perturbed)

        pkg_a, pkg_b = build_package(req_a), build_package(req_b)
        kept_a = [(e.source_index, e.coeffs) for e in pkg_a.entries if e.kept]
        kept_b = [(e.source_index, e.coeffs) for e in pkg_b.entries if e.kept]
        self.assertEqual(kept_a, kept_b)
        self.assertTrue(kept_a)  # 块 0 原样保留
        self.assertNotEqual(req_a.coeff_grids, req_b.coeff_grids)
        self.assertEqual(
            render_public(parse_package(publish(req_a))),
            render_public(parse_package(publish(req_b))),
        )
        self.assertEqual(publish(req_a), publish(req_b))

    def test_different_public_pixels_break_equality(self):
        pixels = gradient_pixels(16, 16, seed=12)
        req_a = make_request(pixels, masks=(mask(0, 0, 4, 4),), gray=0)
        # 把一个公开格改掉，重编码结果必须不同。
        pixels2 = [row[:] for row in pixels]
        pixels2[5][5] = (pixels2[5][5] + 91) % 256
        req_b = make_request(pixels2, masks=(mask(0, 0, 4, 4),), gray=0)
        self.assertNotEqual(publish(req_a), publish(req_b))

    def test_deterministic_repeat(self):
        pixels = gradient_pixels(24, 24, seed=13)
        req = make_request(
            pixels,
            rotation=3,
            crop=CropRect(1, 2, 20, 22),
            masks=(mask(3, 3, 10, 10),),
            gray=160,
        )
        self.assertEqual(publish(req), publish(req))


class TestPackageFormat(unittest.TestCase):
    def test_roundtrip_parse(self):
        pixels = gradient_pixels(16, 24, seed=14)
        req = make_request(
            pixels,
            rotation=2,
            crop=CropRect(1, 1, 15, 23),
            masks=(mask(0, 0, 5, 5),),
            gray=11,
            quant_table=UNIFORM_Q,
        )
        data = publish(req)
        self.assertTrue(data.startswith(b"DCTPKG1"))
        pkg = parse_package(data)
        self.assertEqual(pkg.source_width, 16)
        self.assertEqual(pkg.source_height, 24)
        self.assertEqual(pkg.rotation, 2)
        self.assertEqual(pkg.gray, 11)
        self.assertEqual(pkg.quant_table, tuple(UNIFORM_Q))
        self.assertEqual(len(pkg.masks), 1)
        # 目录严格按源块顺序。
        indices = [e.source_index for e in pkg.entries]
        self.assertEqual(indices, sorted(indices))
        self.assertEqual(render_public(pkg), render_public(parse_package(data)))

    def test_parse_rejects_truncation_and_garbage(self):
        pixels = gradient_pixels(16, 16, seed=15)
        data = publish(make_request(pixels, masks=(mask(1, 1, 3, 3),)))
        for cut in (0, 1, 7, 32, len(data) - 1, len(data) - 64):
            with self.assertRaises(ValueError):
                parse_package(data[:cut])
        with self.assertRaises(ValueError):
            parse_package(b"XXXXXXX" + data[7:])
        with self.assertRaises(ValueError):
            parse_package(data + b"\x00")  # 尾部多余字节

    def test_parse_rejects_bad_fields(self):
        pixels = gradient_pixels(16, 16, seed=16)
        data = bytearray(publish(make_request(pixels)))
        data[11] = 9  # 非法 rotation
        with self.assertRaises(ValueError):
            parse_package(bytes(data))


if __name__ == "__main__":
    unittest.main()
