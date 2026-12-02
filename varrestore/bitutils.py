"""Low-level bit / byte helpers.

Conventions enforced throughout the library
------------------------------------------
* Bit numbering is always from the least significant bit (LSB == bit 0),
  regardless of the target endianness.
* Endianness only governs how a byte string is folded into an integer:
  little-endian places ``data[i]`` at bits ``[8*i, 8*i+8)``; big-endian places
  ``data[i]`` at bits ``[8*(n-1-i), 8*(n-1-i)+8)``.
* A *known mask* is an integer with the same LSB-first numbering: bit ``i`` is
  set exactly when variable/source bit ``i`` was readable from the snapshot.
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable


class Endianness(str, Enum):
    """Target memory endianness.  The enum value is the lowercase name."""

    LITTLE = "little"
    BIG = "big"

    @classmethod
    def parse(cls, value: "Endianness | str | None",
              default: "Endianness | str | None" = None) -> "Endianness":
        if value is None:
            if isinstance(default, cls):
                return default
            return cls.LITTLE
        if isinstance(value, Endianness):
            return value
        text = str(value).strip().lower()
        for member in cls:
            if member.value == text or member.name.lower() == text:
                return member
        raise ValueError(f"unknown endianness {value!r}; expected 'little' or 'big'")


def as_int(value: int | str, *, name: str = "value") -> int:
    """Parse an integer or a hex-ish string (``"0x10"``, ``"16"``)."""
    if isinstance(value, bool):  # pragma: no cover - bool is an int subclass
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name} is an empty string")
        try:
            # int(s, 0) understands 0x/0o/0b prefixes and plain decimal.
            return int(text, 0)
        except ValueError:
            try:
                return int(text, 16)
            except ValueError as exc:
                raise ValueError(f"{name}={value!r} is not an integer") from exc
    raise TypeError(f"{name} must be an int or string, got {type(value).__name__}")


def bit_mask(width: int) -> int:
    """Return ``(1 << width) - 1``; ``width <= 0`` yields ``0``."""
    if width <= 0:
        return 0
    return (1 << width) - 1


def mask_has_bit(mask: int, bit: int) -> bool:
    return ((mask >> bit) & 1) == 1


def assemble_bytes(data: bytes, endianness: Endianness) -> int:
    """Fold ``data`` into an integer using ``endianness``.

    The resulting integer uses LSB-first bit numbering (standard Python
    integer layout); endianness only changes which byte lands where.
    """
    if endianness is Endianness.LITTLE:
        return int.from_bytes(data, "little", signed=False)
    return int.from_bytes(data, "big", signed=False)


def byte_known_mask(known_bytes: Iterable[bool], size: int, endianness: Endianness) -> int:
    """Build an LSB-first *bit* known-mask from per-byte availability.

    ``known_bytes[i]`` describes the byte at linear address ``start + i``.
    A present byte contributes its whole 8-bit slot of the assembled integer.
    """
    mask = 0
    for i, known in enumerate(known_bytes):
        if not known:
            continue
        if endianness is Endianness.LITTLE:
            bit_base = 8 * i
        else:
            bit_base = 8 * (size - 1 - i)
        mask |= 0xFF << bit_base
    return mask


def extract_bits(value: int, bit_offset: int, width: int) -> int:
    """Extract ``width`` bits starting at LSB-numbered ``bit_offset``."""
    if width <= 0:
        return 0
    return (value >> bit_offset) & bit_mask(width)


def shift_mask(mask: int, bit_offset: int, width: int) -> int:
    """Shift a source mask so source bits ``[offset, offset+width)`` map to
    destination bits ``[0, width)``.

    Bits of the source mask outside the requested window are discarded.
    """
    if width <= 0:
        return 0
    return (mask >> bit_offset) & bit_mask(width)


def parse_hex_bytes(value: bytes | str | list[int]) -> bytes:
    """Accept ``bytes``, a hex string (whitespace tolerated) or a list of ints."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        text = value.replace(" ", "").replace("\n", "").replace("\t", "")
        if text.startswith("0x"):
            text = text[2:]
        if len(text) % 2:
            text = "0" + text
        return bytes.fromhex(text)
    if isinstance(value, (list, tuple)):
        return bytes(int(b) & 0xFF for b in value)
    raise TypeError(f"cannot interpret {type(value).__name__} as bytes")
