"""测试共用的合成数据构造工具。"""

from __future__ import annotations

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dct_redactor.geometry import CropRect, MaskRect, ReleaseRequest
from dct_redactor.publisher import pixels_to_coeffs

UNIFORM_Q = tuple([8] * 64)
MIXED_Q = tuple(
    [
        16 if (u + v) % 3 == 0 else 8 if (u + v) % 3 == 1 else 4
        for u in range(8)
        for v in range(8)
    ]
)


def gradient_pixels(width: int, height: int, seed: int = 1) -> list[list[int]]:
    """确定性合成灰度图：平滑梯度加确定性扰动，能量分散在多个 DCT 频率。"""
    rng = random.Random(seed)
    rows = []
    for y in range(height):
        row = []
        for x in range(width):
            base = (x * 13 + y * 7 + (x * y) % 11) % 256
            wobble = rng.randint(0, 5) - 2
            row.append(max(0, min(255, base + wobble)))
        rows.append(row)
    return rows


def flat_pixels(width: int, height: int, value: int) -> list[list[int]]:
    return [[value] * width for _ in range(height)]


def make_request(
    pixels: list[list[int]],
    quant_table=UNIFORM_Q,
    rotation: int = 0,
    crop: CropRect | None = None,
    masks=(),
    gray: int = 0,
) -> ReleaseRequest:
    height = len(pixels)
    width = len(pixels[0])
    grids = pixels_to_coeffs(pixels, quant_table)
    if crop is None:
        cw, ch = (width, height) if rotation % 2 == 0 else (height, width)
        crop = CropRect(0, 0, cw, ch)
    return ReleaseRequest(
        coeff_grids=grids,
        quant_table=tuple(quant_table),
        rotation=rotation,
        crop=crop,
        masks=tuple(masks),
        gray=gray,
        blocks_per_row=width // 8,
    )


def mask(x0: int, y0: int, x1: int, y1: int) -> MaskRect:
    return MaskRect(x0, y0, x1, y1)
