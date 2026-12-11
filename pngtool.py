"""Minimal, dependency-free PNG tooling for the local density-selection study.

Everything here uses only the Python standard library. It supports exactly the
subset of PNG used by the synthetic fixtures in this workspace:

* 8-bit truecolor with no alpha (color type 2, bit depth 8)
* one image descriptor (IHDR), one image data stream (IDAT)
* the five canonical scanline filters (0-4) on read; filter 0 on write
* physical pixel density via the pHYs chunk
* textual metadata via tEXt / zTXt / iTXt (which the sanitizer removes)

The module is deliberately small but strict: CRCs are verified on read and
regenerated on write so the produced files are well-formed PNG.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Chunk type IDs handled by name in this study.
IHDR = b"IHDR"
IDAT = b"IDAT"
IEND = b"IEND"
PHYS = b"pHYs"
TEXT = b"tEXt"
ZTEXT = b"zTXt"
ITEXT = b"iTXt"
GAMA = b"gAMA"

# Every chunk type whose payload is human-readable metadata that must never
# survive publication. The task names tEXt explicitly; zTXt and iTXt are the
# compressed/Unicode siblings and carry the same leakage risk.
TEXTUAL_CHUNK_TYPES = frozenset({TEXT, ZTEXT, ITEXT})


@dataclass(frozen=True)
class Chunk:
    """One raw PNG chunk: 4-byte type plus payload, with its verified CRC."""

    type: bytes
    data: bytes

    def encode(self) -> bytes:
        body = self.type + self.data
        crc = zlib.crc32(body) & 0xFFFFFFFF
        return struct.pack(">I", len(self.data)) + body + struct.pack(">I", crc)


def make_chunk(chunk_type: bytes, data: bytes) -> Chunk:
    return Chunk(chunk_type, data)


def make_text_chunk(keyword: str, text: str) -> Chunk:
    """Build a Latin-1 tEXt chunk: keyword\\0text."""
    payload = keyword.encode("latin-1") + b"\x00" + text.encode("latin-1")
    return Chunk(TEXT, payload)


def make_ztxt_chunk(keyword: str, text: str) -> Chunk:
    """Build a zTXt chunk: keyword\\0 compression-method(0) zlib(text)."""
    head = keyword.encode("latin-1") + b"\x00\x00"
    payload = head + zlib.compress(text.encode("latin-1"), 9)
    return Chunk(ZTEXT, payload)


def make_itxt_chunk(keyword: str, text: str) -> Chunk:
    """Build an iTXt chunk (compression flag 0, no translation tag)."""
    kw = keyword.encode("utf-8")
    value = text.encode("utf-8")
    payload = (
        kw
        + b"\x00"
        + struct.pack(">BB", 0, 0)  # compression flag 0, method 0
        + b"\x00"  # empty language tag
        + b"\x00"  # empty translated keyword
        + value
    )
    return Chunk(ITEXT, payload)


def make_phys_chunk(pixels_per_meter_x: int, pixels_per_meter_y: int) -> Chunk:
    data = struct.pack(">IIB", pixels_per_meter_x, pixels_per_meter_y, 1)
    return Chunk(PHYS, data)


def parse_phys(chunk: Chunk) -> tuple[int, int, int]:
    ppu_x, ppu_y, unit = struct.unpack(">IIB", chunk.data)
    return ppu_x, ppu_y, unit


def dpi_to_ppm(dpi: float) -> int:
    # 1 inch == 0.0254 metre.
    return round(dpi / 0.0254)


def ppm_to_dpi(ppm: int) -> float:
    return ppm * 0.0254


def read_chunks(path: str) -> list[Chunk]:
    """Read a PNG file and verify every chunk CRC."""
    with open(path, "rb") as handle:
        blob = handle.read()
    if not blob.startswith(PNG_SIGNATURE):
        raise ValueError(f"{path}: missing PNG signature")
    offset = len(PNG_SIGNATURE)
    chunks: list[Chunk] = []
    while offset < len(blob):
        (length,) = struct.unpack(">I", blob[offset : offset + 4])
        chunk_type = blob[offset + 4 : offset + 8]
        data = blob[offset + 8 : offset + 8 + length]
        (crc,) = struct.unpack(
            ">I", blob[offset + 8 + length : offset + 12 + length]
        )
        expected = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        if crc != expected:
            raise ValueError(f"{path}: CRC mismatch in {chunk_type!r}")
        chunks.append(Chunk(chunk_type, data))
        offset += 12 + length
    if not chunks or chunks[0].type != IHDR:
        raise ValueError(f"{path}: IHDR is not the first chunk")
    if not chunks or chunks[-1].type != IEND:
        raise ValueError(f"{path}: IEND is not the last chunk")
    return chunks


def write_chunks(path: str, chunks: list[Chunk]) -> None:
    if not chunks or chunks[0].type != IHDR or chunks[-1].type != IEND:
        raise ValueError("refusing to write a PNG without IHDR...IEND framing")
    with open(path, "wb") as handle:
        handle.write(PNG_SIGNATURE)
        for chunk in chunks:
            handle.write(chunk.encode())


def parse_ihdr(chunk: Chunk) -> tuple[int, int, int, int, int]:
    width, height, bit_depth, color_type, compression, filter_method, interlace = (
        struct.unpack(">IIBBBBB", chunk.data)
    )
    if compression != 0 or filter_method != 0:
        raise ValueError("unsupported PNG compression/filter method")
    return width, height, bit_depth, color_type, interlace


def make_ihdr(width: int, height: int, color_type: int = 2) -> Chunk:
    # bit depth 8, compression 0, filter 0, interlace 0
    return Chunk(IHDR, struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_pixels(chunks: list[Chunk]) -> tuple[int, int, bytes]:
    """Undo zlib and all per-scanline filters; return (w, h, raw RGB bytes)."""
    ihdr = next(c for c in chunks if c.type == IHDR)
    width, height, bit_depth, color_type, _ = parse_ihdr(ihdr)
    if bit_depth != 8 or color_type != 2:
        raise ValueError("only 8-bit RGB (color type 2) fixtures are supported")
    channels = 3
    stride = width * channels
    compressed = b"".join(c.data for c in chunks if c.type == IDAT)
    data = zlib.decompress(compressed)
    raw = bytearray(stride * height)
    pos = 0
    for row in range(height):
        filter_type = data[pos]
        pos += 1
        line = data[pos : pos + stride]
        pos += stride
        prev = raw[(row - 1) * stride : row * stride] if row else b"\x00" * stride
        out = bytearray(stride)
        for i, value in enumerate(line):
            left = out[i - channels] if i >= channels else 0
            up = prev[i]
            up_left = prev[i - channels] if i >= channels else 0
            if filter_type == 0:
                out[i] = value
            elif filter_type == 1:
                out[i] = (value + left) & 0xFF
            elif filter_type == 2:
                out[i] = (value + up) & 0xFF
            elif filter_type == 3:
                out[i] = (value + ((left + up) // 2)) & 0xFF
            elif filter_type == 4:
                out[i] = (value + _paeth(left, up, up_left)) & 0xFF
            else:
                raise ValueError(f"unknown scanline filter {filter_type}")
        raw[row * stride : (row + 1) * stride] = out
    if pos != len(data):
        raise ValueError("trailing bytes inside IDAT stream")
    return width, height, bytes(raw)


def encode_pixels(width: int, height: int, rgb: bytes, color_type: int = 2) -> Chunk:
    """Encode RGB bytes with filter type 0 on every scanline."""
    channels = 3
    if color_type != 2:
        raise ValueError("only color type 2 is supported on write")
    stride = width * channels
    if len(rgb) != stride * height:
        raise ValueError("pixel buffer does not match declared dimensions")
    raw = bytearray()
    for row in range(height):
        raw.append(0)
        raw.extend(rgb[row * stride : (row + 1) * stride])
    return Chunk(IDAT, zlib.compress(bytes(raw), 6))


def chunk_types(chunks: list[Chunk]) -> list[bytes]:
    return [c.type for c in chunks]


def textual_chunks(chunks: list[Chunk]) -> list[Chunk]:
    return [c for c in chunks if c.type in TEXTUAL_CHUNK_TYPES]


def has_keyword(chunks: list[Chunk], keyword: str) -> bool:
    needle = keyword.encode("latin-1") + b"\x00"
    for chunk in textual_chunks(chunks):
        if chunk.data.startswith(needle):
            return True
    return False
