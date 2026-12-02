"""块级编码管线：量化系数 -> 像素 -> 打码 -> 重新量化，以及块分类。"""

from __future__ import annotations

from .geometry import ReleaseRequest
from .dct import BLOCK, forward_dct, inverse_dct
from .quant import dequantize, quantize, to_pixel

I16_MIN = -32768
I16_MAX = 32767


def decode_block_to_pixels(
    coeffs: tuple[tuple[int, ...], ...] | list[list[int]],
    quant_table: tuple[int, ...] | list[int],
) -> list[list[int]]:
    """量化系数块 -> 逆量化 -> 正交 IDCT -> 取整限幅的 8x8 像素。"""
    if len(coeffs) != BLOCK or any(len(row) != BLOCK for row in coeffs):
        raise ValueError("系数块必须是 8x8")
    if len(quant_table) != BLOCK * BLOCK:
        raise ValueError("量化表长度必须为 64")
    deq = [[0.0] * BLOCK for _ in range(BLOCK)]
    for u in range(BLOCK):
        for v in range(BLOCK):
            step = quant_table[u * BLOCK + v]
            deq[u][v] = dequantize(int(coeffs[u][v]), step)
    raw = inverse_dct(deq)
    return [[to_pixel(raw[y][x]) for x in range(BLOCK)] for y in range(BLOCK)]


def encode_pixels(
    pixels: list[list[int]] | tuple[tuple[int, ...], ...],
    quant_table: tuple[int, ...] | list[int],
) -> tuple[tuple[int, ...], ...]:
    """8x8 像素 -> 正交 DCT -> 按同一量化规则重新编码（半整数远离零）。"""
    if len(pixels) != BLOCK or any(len(row) != BLOCK for row in pixels):
        raise ValueError("像素块必须是 8x8")
    if len(quant_table) != BLOCK * BLOCK:
        raise ValueError("量化表长度必须为 64")
    floats = [[float(pixels[y][x]) for x in range(BLOCK)] for y in range(BLOCK)]
    coeffs = forward_dct(floats)
    out: list[tuple[int, ...]] = []
    for u in range(BLOCK):
        row: list[int] = []
        for v in range(BLOCK):
            step = quant_table[u * BLOCK + v]
            q = quantize(coeffs[u][v], step)
            if not (I16_MIN <= q <= I16_MAX):
                raise OverflowError(
                    f"重新量化的系数 ({u},{v})={q} 超出 int16 范围"
                )
            row.append(q)
        out.append(tuple(row))
    return tuple(out)


def block_status(
    req: ReleaseRequest, block_index: int
) -> tuple[str, list[list[bool]] | None]:
    """判定一个源块的处置方式。

    返回 ``("omitted", None)``（整块不可见）、
    ``("kept", None)``（完全可见且未碰遮盖，原样保留）或
    ``("reencoded", public_grid)``（碰到裁框边缘或遮盖，需要重编码；
    public_grid[y][x] 为 True 表示该格可公开、False 表示置灰）。
    """
    bpr = req.blocks_per_row
    block_col = block_index % bpr
    block_row = block_index // bpr
    width, height = req.source_width, req.source_height
    canvas_w, canvas_h = (
        (width, height) if req.rotation % 2 == 0 else (height, width)
    )

    public_grid: list[list[bool]] = [[True] * BLOCK for _ in range(BLOCK)]
    any_visible = False
    any_hidden = False

    for ly in range(BLOCK):
        for lx in range(BLOCK):
            sx = block_col * BLOCK + lx
            sy = block_row * BLOCK + ly
            # 源坐标正推到旋转后的显示画布坐标，再依次过裁框与遮盖判定。
            dx, dy = _map_source_to_display(sx, sy, width, height, req.rotation)
            if not (0 <= dx < canvas_w and 0 <= dy < canvas_h):  # pragma: no cover
                any_hidden = True
                public_grid[ly][lx] = False
                continue
            if not req.crop.contains(dx, dy):
                any_hidden = True
                public_grid[ly][lx] = False
                continue
            px = dx - req.crop.x0
            py = dy - req.crop.y0
            masked = any(m.contains(px, py) for m in req.masks)
            if masked:
                any_hidden = True
                public_grid[ly][lx] = False
            else:
                any_visible = True

    if not any_visible:
        return "omitted", None
    if not any_hidden:
        return "kept", None
    return "reencoded", public_grid


def reencode_block(
    req: ReleaseRequest, block_index: int, public_grid: list[list[bool]]
) -> tuple[tuple[int, ...], ...]:
    """按题面管线重编码单个受影响块。"""
    pixels = decode_block_to_pixels(req.coeff_grids[block_index], req.quant_table)
    for ly in range(BLOCK):
        for lx in range(BLOCK):
            if not public_grid[ly][lx]:
                pixels[ly][lx] = req.gray
    return encode_pixels(pixels, req.quant_table)


def _map_source_to_display(
    sx: int, sy: int, width: int, height: int, rotation: int
) -> tuple[int, int]:
    """源图坐标正推到显示画布坐标（map_display_to_source 的逆）。"""
    if rotation == 0:
        return sx, sy
    if rotation == 1:  # 顺时针 90 度：(x,y) -> (y, W-1-x)
        return sy, width - 1 - sx
    if rotation == 2:  # 180 度
        return width - 1 - sx, height - 1 - sy
    if rotation == 3:  # 顺时针 270 度：(x,y) -> (H-1-y, x)
        return height - 1 - sy, sx
    raise ValueError(f"rotation 必须是 0/1/2/3，收到 {rotation!r}")
