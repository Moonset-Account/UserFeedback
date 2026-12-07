"""Narrow signed-offset and wide-pointer codecs plus heap geometry helpers.

All encoding is strict: values outside the signed two's-complement range raise
:class:`~heap_planner.model.EncodingError` instead of silently truncating.
"""

from __future__ import annotations

from .model import EncodingError


def signed_range(bits: int) -> tuple[int, int]:
    """Return ``(minimum, maximum)`` representable signed values for ``bits``."""
    if bits <= 0 or bits % 8 != 0:
        raise EncodingError(f"unsupported signed width bits={bits!r}")
    half = 1 << (bits - 1)
    return -half, half - 1


def encode_signed(value: int, bits: int, endian: str = "little") -> bytes:
    """Encode ``value`` as a signed ``bits``-bit two's-complement word."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise EncodingError(f"offset must be an int, got {type(value)!r}")
    lo, hi = signed_range(bits)
    if not (lo <= value <= hi):
        raise EncodingError(
            f"offset {value} is outside signed {bits}-bit range [{lo}, {hi}]"
        )
    width = bits // 8
    return int(value).to_bytes(width, byteorder=endian, signed=True)


def decode_signed(raw: bytes, bits: int, endian: str = "little") -> int:
    """Decode a signed ``bits``-bit word from ``raw`` (exact width required)."""
    width = bits // 8
    if len(raw) != width:
        raise EncodingError(
            f"expected {width} bytes for {bits}-bit offset, got {len(raw)}"
        )
    return int.from_bytes(raw, byteorder=endian, signed=True)


def encode_unsigned(value: int, bits: int, endian: str = "little") -> bytes:
    """Encode an unsigned ``bits``-bit wide pointer."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise EncodingError(f"pointer must be an int, got {type(value)!r}")
    if value < 0 or value >= (1 << bits):
        raise EncodingError(
            f"pointer 0x{value:x} outside unsigned {bits}-bit range"
        )
    return int(value).to_bytes(bits // 8, byteorder=endian, signed=False)


def decode_unsigned(raw: bytes, bits: int, endian: str = "little") -> int:
    """Decode an unsigned ``bits``-bit pointer."""
    width = bits // 8
    if len(raw) != width:
        raise EncodingError(
            f"expected {width} bytes for {bits}-bit pointer, got {len(raw)}"
        )
    return int.from_bytes(raw, byteorder=endian, signed=False)


def narrow_window(base: int, bits: int) -> tuple[int, int]:
    """Absolute address interval reachable by a narrow offset from ``base``."""
    lo, hi = signed_range(bits)
    return base + lo, base + hi


def narrow_offset(target_address: int, base: int) -> int:
    """Raw signed offset of ``target_address`` relative to ``base``."""
    return target_address - base


def is_narrow_reachable(target_address: int, base: int, bits: int) -> bool:
    """Whether ``target_address`` has a representable narrow offset."""
    lo, hi = signed_range(bits)
    return lo <= target_address - base <= hi


def check_narrow_reachable(target_address: int, base: int, bits: int) -> int:
    """Return the offset if encodable, otherwise raise :class:`EncodingError`."""
    offset = narrow_offset(target_address, base)
    lo, hi = signed_range(bits)
    if not (lo <= offset <= hi):
        raise EncodingError(
            f"address 0x{target_address:x} is not reachable from base 0x{base:x} "
            f"with {bits}-bit narrow offsets (offset {offset} outside "
            f"[{lo}, {hi}])"
        )
    return offset


def align_up(address: int, alignment: int) -> int:
    """Smallest ``x >= address`` with ``x % alignment == 0``."""
    if alignment <= 0 or (alignment & (alignment - 1)) != 0:
        raise ValueError(f"alignment must be a positive power of two, got {alignment}")
    return ((address + alignment - 1) // alignment) * alignment


def aligned_starts(start: int, end: int, alignment: int, size: int = 0) -> list[int]:
    """All aligned starts ``a`` with ``start <= a`` and ``a + size <= end``."""
    first = align_up(start, alignment)
    limit = end - size
    if limit < first:
        return []
    return list(range(first, limit + 1, alignment))


def intervals_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """Whether half-open intervals ``[a_start, a_end)`` and ``[b_start,b_end)`` overlap."""
    return a_start < b_end and b_start < a_end


def find_free_aligned_slot(
    start: int,
    end: int,
    alignment: int,
    size: int,
    occupied: list[tuple[int, int]],
    *,
    preferred: int | None = None,
) -> int | None:
    """First aligned slot of ``size`` bytes inside ``[start, end)`` avoiding ``occupied``.

    With ``preferred`` given, the earliest feasible candidate at or after
    ``preferred`` is returned; if no such candidate exists, the earliest
    feasible candidate overall is returned.
    """
    candidates = aligned_starts(start, end, alignment, size)

    def feasible(addr: int) -> bool:
        end_addr = addr + size
        return all(
            not intervals_overlap(addr, end_addr, o_start, o_end)
            for o_start, o_end in occupied
        )

    if preferred is not None:
        for addr in candidates:
            if addr >= preferred and feasible(addr):
                return addr
    for addr in candidates:
        if feasible(addr):
            return addr
    return None
