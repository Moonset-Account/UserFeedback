"""显示变换的坐标几何：四分之一圈旋转、整数裁框、遮盖矩形。

坐标系约定：
- 源图宽 ``width``、高 ``height``，像素坐标 (x, y)，原点在左上角，x 向右、y 向下。
- 旋转 ``rotation`` 为顺时针四分之一圈次数（0/1/2/3）。
- 裁框与遮盖都在“旋转后的显示画布”坐标系中，矩形为半开区间 [x0, x1) × [y0, y1)。
- 裁框之后的画布称为公开版，公开版坐标 (px, py) 与显示坐标的关系是
  ``px = dx - crop.x0``、``py = dy - crop.y0``。
"""

from __future__ import annotations

from dataclasses import dataclass

ROTATIONS = (0, 1, 2, 3)


def rotated_size(width: int, height: int, rotation: int) -> tuple[int, int]:
    """旋转后画布的 (宽, 高)。"""
    if rotation not in ROTATIONS:
        raise ValueError(f"rotation 必须是 0/1/2/3，收到 {rotation!r}")
    if rotation & 1:
        return height, width
    return width, height


def map_display_to_source(
    dx: int, dy: int, width: int, height: int, rotation: int
) -> tuple[int, int]:
    """显示画布坐标 (dx, dy) 反查源图坐标 (sx, sy)。"""
    if rotation == 0:
        return dx, dy
    if rotation == 1:  # 顺时针 90 度
        return width - 1 - dy, dx
    if rotation == 2:  # 180 度
        return width - 1 - dx, height - 1 - dy
    if rotation == 3:  # 顺时针 270 度
        return dy, height - 1 - dx
    raise ValueError(f"rotation 必须是 0/1/2/3，收到 {rotation!r}")


@dataclass(frozen=True)
class CropRect:
    """整数裁框，半开区间，坐标位于旋转后的显示画布。"""

    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    def contains(self, x: int, y: int) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    def validate(self, canvas_w: int, canvas_h: int) -> None:
        if not (
            0 <= self.x0 < self.x1 <= canvas_w
            and 0 <= self.y0 < self.y1 <= canvas_h
        ):
            raise ValueError(
                f"裁框 {self} 越界或为空，显示画布为 {canvas_w}x{canvas_h}"
            )


@dataclass(frozen=True)
class MaskRect:
    """公开版上的遮盖矩形，半开区间，坐标位于裁框后的公开版。"""

    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    def contains(self, x: int, y: int) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    def validate(self, public_w: int, public_h: int) -> None:
        if not (
            0 <= self.x0 < self.x1 <= public_w
            and 0 <= self.y0 < self.y1 <= public_h
        ):
            raise ValueError(
                f"遮盖矩形 {self} 越界或为空，公开版为 {public_w}x{public_h}"
            )


@dataclass(frozen=True)
class ReleaseRequest:
    """一次发布的全部输入。

    coeff_grids: 按源块顺序（块行优先）排列的 8x8 量化系数字面量，
                 每个块为 8 行 x 8 列的整数嵌套序列。
    quant_table: 长度 64 的量化步长，按 8x8 自然顺序（u*8+v）排列。
    rotation:    顺时针四分之一圈次数。
    crop/masks:  见类级文档。
    gray:        不可公开格子统一置成的灰度（0..255）。
    blocks_per_row: 源图每一行的 8x8 块数。
    """

    coeff_grids: tuple[tuple[tuple[int, ...], ...], ...]
    quant_table: tuple[int, ...]
    rotation: int
    crop: CropRect
    masks: tuple[MaskRect, ...]
    gray: int
    blocks_per_row: int

    @property
    def blocks_per_col(self) -> int:
        if self.blocks_per_row <= 0:
            return 0
        return len(self.coeff_grids) // self.blocks_per_row

    @property
    def source_width(self) -> int:
        return self.blocks_per_row * 8

    @property
    def source_height(self) -> int:
        return self.blocks_per_col * 8
