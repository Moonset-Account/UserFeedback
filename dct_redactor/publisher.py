"""发布器：输入量化系数包与显示变换，输出确定性的外发字节包。"""

from __future__ import annotations

from .coding import (
    I16_MAX,
    I16_MIN,
    block_status,
    encode_pixels,
    reencode_block,
)
from .dct import BLOCK
from .geometry import (
    ROTATIONS,
    CropRect,
    MaskRect,
    ReleaseRequest,
    rotated_size,
)
from .package import (
    BlockEntry,
    Package,
    serialize_package,
)
from .quant import PIXEL_MAX, PIXEL_MIN

__all__ = ["publish", "build_package", "pixels_to_coeffs", "validate_request"]


def validate_request(req: ReleaseRequest) -> None:
    """对发布请求做完整的结构性与范围校验。"""
    if not isinstance(req, ReleaseRequest):
        raise ValueError("req 必须是 ReleaseRequest")
    bpr = req.blocks_per_row
    if not isinstance(bpr, int) or bpr <= 0:
        raise ValueError("blocks_per_row 必须是正整数")
    grids = req.coeff_grids
    n_blocks = len(grids)
    if n_blocks == 0 or n_blocks % bpr != 0:
        raise ValueError("块数必须为正且能被 blocks_per_row 整除")
    if n_blocks // bpr <= 0:
        raise ValueError("块行数必须为正")

    qt = req.quant_table
    if len(qt) != BLOCK * BLOCK:
        raise ValueError("量化表长度必须为 64")
    if any(not isinstance(q, int) or q <= 0 or q > 255 for q in qt):
        raise ValueError("量化步长必须是 1..255 的整数")

    for bi, grid in enumerate(grids):
        if len(grid) != BLOCK or any(len(row) != BLOCK for row in grid):
            raise ValueError(f"块 {bi} 必须是 8x8")
        for u in range(BLOCK):
            for v in range(BLOCK):
                q = grid[u][v]
                if not isinstance(q, int) or not (I16_MIN <= q <= I16_MAX):
                    raise ValueError(
                        f"块 {bi} 的量化系数 ({u},{v}) 超出 int16 范围"
                    )

    if req.rotation not in ROTATIONS:
        raise ValueError("rotation 必须是 0/1/2/3")
    if not (PIXEL_MIN <= req.gray <= PIXEL_MAX):
        raise ValueError("gray 必须在 0..255 之间")

    width, height = req.source_width, req.source_height
    canvas_w, canvas_h = rotated_size(width, height, req.rotation)
    if not isinstance(req.crop, CropRect):
        raise ValueError("crop 必须是 CropRect")
    req.crop.validate(canvas_w, canvas_h)
    for m in req.masks:
        if not isinstance(m, MaskRect):
            raise ValueError("masks 元素必须是 MaskRect")
        m.validate(req.crop.width, req.crop.height)


def build_package(req: ReleaseRequest) -> Package:
    """按规则分类处理全部源块并组装 Package（尚未序列化）。"""
    validate_request(req)
    entries: list[BlockEntry] = []
    for bi in range(len(req.coeff_grids)):
        status, public_grid = block_status(req, bi)
        if status == "omitted":
            continue
        if status == "kept":
            entries.append(
                BlockEntry(source_index=bi, kept=True, coeffs=req.coeff_grids[bi])
            )
        else:
            assert public_grid is not None
            new_coeffs = reencode_block(req, bi, public_grid)
            entries.append(
                BlockEntry(source_index=bi, kept=False, coeffs=new_coeffs)
            )
    if not entries:
        raise ValueError("裁框导致没有任何可见块，无法发布空包")
    return Package(
        source_width=req.source_width,
        source_height=req.source_height,
        rotation=req.rotation,
        crop=req.crop,
        masks=tuple(req.masks),
        gray=req.gray,
        quant_table=tuple(req.quant_table),
        entries=tuple(entries),
    )


def publish(req: ReleaseRequest) -> bytes:
    """发布主入口：返回可直接外发的确定性字节包。"""
    return serialize_package(build_package(req))


def pixels_to_coeffs(
    pixels: list[list[int]] | tuple[tuple[int, ...], ...],
    quant_table: tuple[int, ...] | list[int],
) -> tuple[tuple[tuple[int, ...], ...], ...]:
    """把整幅灰度像素图按 8x8 分块编码为量化系数（测试与便捷构造用）。"""
    height = len(pixels)
    if height == 0 or height % BLOCK != 0:
        raise ValueError("像素图高必须是正的 8 的倍数")
    width = len(pixels[0])
    if width == 0 or width % BLOCK != 0:
        raise ValueError("像素图宽必须是正的 8 的倍数")
    if any(len(row) != width for row in pixels):
        raise ValueError("像素图各行宽度必须一致")
    for row in pixels:
        for p in row:
            if not isinstance(p, int) or not (PIXEL_MIN <= p <= PIXEL_MAX):
                raise ValueError("像素必须是 0..255 的整数")
    blocks: list[tuple[tuple[int, ...], ...]] = []
    for by in range(0, height, BLOCK):
        for bx in range(0, width, BLOCK):
            block = [
                [pixels[by + ly][bx + lx] for lx in range(BLOCK)]
                for ly in range(BLOCK)
            ]
            blocks.append(encode_pixels(block, quant_table))
    return tuple(blocks)
