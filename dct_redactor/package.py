"""外发系数包的二进制封包、解析与接收方渲染。

字节格式（版本 1，所有多字节整数均为网络字节序/大端）::

    偏移   字段
    0      magic "DCTPKG1"（7 字节）
    7      u16 source_width（像素，8 的倍数）
    9      u16 source_height
    11     u8  rotation（0..3）
    12     i32 crop_x0, i32 crop_y0, i32 crop_x1, i32 crop_y1（16 字节）
    28     u32 mask_count
    32     u8  gray
    33     mask 记录 × mask_count：i32 x0, i32 y0, i32 x1, i32 y1（16 字节/条）
    ...    u8  量化表 × 64（自然顺序 u*8+v）
    ...    u32 block_count
    ...    目录 × block_count：u32 source_index, u8 flags
           （flags bit0 = 原样保留，bit1 = 重编码）
    ...    块数据 × block_count：int16 系数 × 64（按 8x8 自然顺序）

块按源块顺序（源块索引升序）装包，因此目录的 source_index 单调递增。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .coding import decode_block_to_pixels
from .dct import BLOCK
from .geometry import (
    CropRect,
    MaskRect,
    ROTATIONS,
    ReleaseRequest,
    rotated_size,
)

MAGIC = b"DCTPKG1"
FLAG_KEPT = 0x01
FLAG_REENCODED = 0x02
# 字段顺序：magic(7s) + 源宽 H + 源高 H + rotation B + 裁框 iiii +
# mask_count I + gray B。首字符用 "=" 表示“标准大小、原生字节序、无对齐填充”，
# 再统一手动改用 ">"（大端、同样无填充），头部恰好 33 字节。
HEADER_FIXED = struct.Struct(">7sHHBiiiiIB")
assert HEADER_FIXED.size == 7 + 2 + 2 + 1 + 16 + 4 + 1, HEADER_FIXED.size
MASK_STRUCT = struct.Struct(">iiii")
DIR_STRUCT = struct.Struct(">IB")  # u32 source_index + u8 flags
COEFF_STRUCT = struct.Struct(">64h")


@dataclass(frozen=True)
class BlockEntry:
    """目录条目：源块索引、处置标志与 8x8 量化系数。"""

    source_index: int
    kept: bool
    coeffs: tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class Package:
    """解析后的系数包，几何字段与量化表可直接用于解码渲染。"""

    source_width: int
    source_height: int
    rotation: int
    crop: CropRect
    masks: tuple[MaskRect, ...]
    gray: int
    quant_table: tuple[int, ...]
    entries: tuple[BlockEntry, ...]

    @property
    def public_width(self) -> int:
        return self.crop.width

    @property
    def public_height(self) -> int:
        return self.crop.height

    def to_request(self) -> ReleaseRequest:
        """转回与发布器输入同构的请求对象（便于测试对照）。"""
        bpr = self.source_width // BLOCK
        grids = tuple(e.coeffs for e in self.entries)
        return ReleaseRequest(
            coeff_grids=grids,
            quant_table=self.quant_table,
            rotation=self.rotation,
            crop=self.crop,
            masks=self.masks,
            gray=self.gray,
            blocks_per_row=bpr,
        )


def serialize_package(pkg: Package) -> bytes:
    """把 Package 序列化为确定性字节串。"""
    parts: list[bytes] = []
    parts.append(
        HEADER_FIXED.pack(
            MAGIC,
            pkg.source_width,
            pkg.source_height,
            pkg.rotation,
            pkg.crop.x0,
            pkg.crop.y0,
            pkg.crop.x1,
            pkg.crop.y1,
            len(pkg.masks),
            pkg.gray,
        )
    )
    for m in pkg.masks:
        parts.append(MASK_STRUCT.pack(m.x0, m.y0, m.x1, m.y1))
    parts.append(bytes(pkg.quant_table))
    parts.append(struct.pack(">I", len(pkg.entries)))
    for e in pkg.entries:
        flag = FLAG_KEPT if e.kept else FLAG_REENCODED
        parts.append(DIR_STRUCT.pack(e.source_index, flag))
    for e in pkg.entries:
        flat = [e.coeffs[u][v] for u in range(BLOCK) for v in range(BLOCK)]
        parts.append(COEFF_STRUCT.pack(*flat))
    return b"".join(parts)


def parse_package(data: bytes) -> Package:
    """解析并严格校验系数包；任何结构错误都抛 ValueError。"""
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("封包必须是字节串")
    buf = memoryview(bytes(data))
    pos = 0
    need = HEADER_FIXED.size
    if len(buf) < need:
        raise ValueError("封包过短，缺少固定头部")
    (
        magic,
        src_w,
        src_h,
        rotation,
        cx0,
        cy0,
        cx1,
        cy1,
        mask_count,
        gray,
    ) = HEADER_FIXED.unpack(buf[:need])
    pos = need
    if magic != MAGIC:
        raise ValueError("magic 不匹配，不是受支持的系数包")
    if rotation not in ROTATIONS:
        raise ValueError(f"rotation 字段非法: {rotation}")
    if not (0 <= gray <= 255):
        raise ValueError(f"gray 字段越界: {gray}")
    if src_w % BLOCK or src_h % BLOCK or src_w == 0 or src_h == 0:
        raise ValueError("源尺寸必须是正的 8 的倍数")

    masks: list[MaskRect] = []
    for _ in range(mask_count):
        if pos + MASK_STRUCT.size > len(buf):
            raise ValueError("封包截断：mask 记录不完整")
        masks.append(MaskRect(*MASK_STRUCT.unpack(buf[pos : pos + MASK_STRUCT.size])))
        pos += MASK_STRUCT.size

    if pos + BLOCK * BLOCK > len(buf):
        raise ValueError("封包截断：量化表不完整")
    quant_table = tuple(int(b) for b in buf[pos : pos + BLOCK * BLOCK])
    pos += BLOCK * BLOCK
    if any(q <= 0 for q in quant_table):
        raise ValueError("量化步长必须全部为正")

    if pos + 4 > len(buf):
        raise ValueError("封包截断：块计数字段缺失")
    block_count = struct.unpack(">I", buf[pos : pos + 4])[0]
    pos += 4

    total_blocks = (src_w // BLOCK) * (src_h // BLOCK)
    # 先顺序读完整个目录（目录全部位于块数据之前）。
    directory: list[tuple[int, int]] = []
    last_index = -1
    for _ in range(block_count):
        if pos + DIR_STRUCT.size > len(buf):
            raise ValueError("封包截断：目录不完整")
        source_index, flag = DIR_STRUCT.unpack(
            buf[pos : pos + DIR_STRUCT.size]
        )
        pos += DIR_STRUCT.size
        if flag not in (FLAG_KEPT, FLAG_REENCODED):
            raise ValueError(f"目录标志位非法: {flag}")
        if not (0 <= source_index < total_blocks):
            raise ValueError(f"源块索引越界: {source_index}")
        if source_index <= last_index:
            raise ValueError("目录必须按源块索引严格递增")
        last_index = source_index
        directory.append((source_index, flag))

    # 再顺序读取每块的 64 个 int16 系数。
    entries: list[BlockEntry] = []
    for source_index, flag in directory:
        if pos + COEFF_STRUCT.size > len(buf):
            raise ValueError("封包截断：块数据不完整")
        flat = COEFF_STRUCT.unpack(buf[pos : pos + COEFF_STRUCT.size])
        pos += COEFF_STRUCT.size
        coeffs = tuple(
            tuple(flat[u * BLOCK + v] for v in range(BLOCK)) for u in range(BLOCK)
        )
        entries.append(
            BlockEntry(
                source_index=source_index,
                kept=flag == FLAG_KEPT,
                coeffs=coeffs,
            )
        )
    if pos != len(buf):
        raise ValueError("封包尾部存在多余字节")

    crop = CropRect(cx0, cy0, cx1, cy1)
    canvas_w, canvas_h = rotated_size(src_w, src_h, rotation)
    crop.validate(canvas_w, canvas_h)
    mask_tuple = tuple(masks)
    for m in mask_tuple:
        m.validate(crop.width, crop.height)

    return Package(
        source_width=src_w,
        source_height=src_h,
        rotation=rotation,
        crop=crop,
        masks=mask_tuple,
        gray=gray,
        quant_table=quant_table,
        entries=tuple(entries),
    )


def render_public(pkg: Package) -> list[list[int]]:
    """接收方按包内显示变换还原公开版灰度图（行优先像素，缺格置 gray）。"""
    canvas_w, canvas_h = rotated_size(
        pkg.source_width, pkg.source_height, pkg.rotation
    )
    bpr = pkg.source_width // BLOCK
    # 先在显示画布上放置已发布的块；被省略块对应的格子保持 None。
    canvas: list[list[int | None]] = [
        [None] * canvas_w for _ in range(canvas_h)
    ]
    for e in pkg.entries:
        pixels = decode_block_to_pixels(e.coeffs, pkg.quant_table)
        block_col = e.source_index % bpr
        block_row = e.source_index // bpr
        for ly in range(BLOCK):
            for lx in range(BLOCK):
                sx = block_col * BLOCK + lx
                sy = block_row * BLOCK + ly
                dx, dy = _source_to_display(
                    sx, sy, pkg.source_width, pkg.source_height, pkg.rotation
                )
                canvas[dy][dx] = pixels[ly][lx]

    out: list[list[int]] = []
    for py in range(pkg.crop.height):
        row: list[int] = []
        dy = pkg.crop.y0 + py
        for px in range(pkg.crop.width):
            dx = pkg.crop.x0 + px
            value = canvas[dy][dx]
            if value is None:
                # 整块不可见而被省略时，接收方按公开遮盖灰度填充。
                value = pkg.gray
            elif any(m.contains(px, py) for m in pkg.masks):
                value = pkg.gray
            row.append(value)
        out.append(row)
    return out


def _source_to_display(
    sx: int, sy: int, width: int, height: int, rotation: int
) -> tuple[int, int]:
    if rotation == 0:
        return sx, sy
    if rotation == 1:
        return sy, width - 1 - sx
    if rotation == 2:
        return width - 1 - sx, height - 1 - sy
    if rotation == 3:
        return height - 1 - sy, sx
    raise ValueError(f"rotation 必须是 0/1/2/3，收到 {rotation!r}")
