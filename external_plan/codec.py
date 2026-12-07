"""Run-length encoding codec for per-key counts.

The planner prices every segment by the *actual* number of bytes produced by
this codec, so key intersection changes costs through real encoded lengths
(fewer distinct keys -> fewer key records; merged counts may grow varints).

Encoding layout (all integers use unsigned LEB128 unless noted):

* unsigned varint ``uvarint(n)``: LEB128, little-endian groups of 7 bits.
* key record: one tag byte followed by the key payload:
  - tag ``0x00``: signed integer key, payload = uvarint(zigzag(key))
  - tag ``0x01``: UTF-8 string key, payload = uvarint(byte_len) + utf8 bytes
* run record: ``encode_key(key) + uvarint(count)``.
* A segment is the concatenation of run records in ascending key order.

The format is deterministic and round-trippable (see :func:`decode_rle`).
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol


class CodecError(ValueError):
    """Raised when encoded data cannot be decoded."""


def uvarint(n: int) -> bytes:
    """Encode a non-negative integer as unsigned LEB128."""
    if not isinstance(n, int) or isinstance(n, bool):
        raise TypeError(f"uvarint expects int, got {type(n).__name__}")
    if n < 0:
        raise ValueError("uvarint cannot encode negative values")
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def read_uvarint(buf: bytes, pos: int) -> tuple[int, int]:
    """Decode one unsigned LEB128 at ``pos``; return ``(value, new_pos)``."""
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise CodecError("truncated uvarint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift > 70:  # pragma: no cover - guards absurd inputs
            raise CodecError("uvarint too long")


def zigzag_encode(n: int) -> int:
    """Map a signed integer to a non-negative one (zig-zag)."""
    return 2 * n if n >= 0 else -2 * n - 1


def zigzag_decode(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def encode_key(key: Any) -> bytes:
    """Encode a single sortable key with a one-byte type tag."""
    if isinstance(key, bool):
        # bool is an int subclass; treat explicitly as integer keys.
        return b"\x00" + uvarint(zigzag_encode(int(key)))
    if isinstance(key, int):
        return b"\x00" + uvarint(zigzag_encode(key))
    if isinstance(key, str):
        raw = key.encode("utf-8")
        return b"\x01" + uvarint(len(raw)) + raw
    raise TypeError(
        f"unsupported key type {type(key).__name__!r}; use int or str keys"
    )


def decode_key(buf: bytes, pos: int) -> tuple[Any, int]:
    if pos >= len(buf):
        raise CodecError("truncated key tag")
    tag = buf[pos]
    pos += 1
    if tag == 0x00:
        value, pos = read_uvarint(buf, pos)
        return zigzag_decode(value), pos
    if tag == 0x01:
        length, pos = read_uvarint(buf, pos)
        if pos + length > len(buf):
            raise CodecError("truncated string key")
        raw = buf[pos : pos + length]
        try:
            key = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CodecError("invalid utf-8 string key") from exc
        return key, pos + length
    raise CodecError(f"unknown key tag 0x{tag:02x}")


def _ordered_keys(counts: Mapping[Any, int]) -> list[Any]:
    keys = list(counts.keys())
    if not keys:
        return []
    # Homogeneous, comparable keys are assumed (the planner validates this).
    return sorted(keys)


def encode_rle(counts: Mapping[Any, int]) -> bytes:
    """Encode per-key counts into the deterministic RLE segment byte string."""
    parts: list[bytes] = []
    for key in _ordered_keys(counts):
        count = counts[key]
        if not isinstance(count, int) or isinstance(count, bool):
            raise TypeError(f"count for key {key!r} must be int")
        if count <= 0:
            raise ValueError(f"count for key {key!r} must be positive, got {count}")
        parts.append(encode_key(key))
        parts.append(uvarint(count))
    return b"".join(parts)


def rle_encoded_size(counts: Mapping[Any, int]) -> int:
    """Return the actual encoded byte length of an RLE segment."""
    return len(encode_rle(counts))


def decode_rle(data: bytes) -> dict[Any, int]:
    """Decode :func:`encode_rle` output back into ``{key: count}``."""
    counts: dict[Any, int] = {}
    pos = 0
    while pos < len(data):
        key, pos = decode_key(data, pos)
        count, pos = read_uvarint(data, pos)
        if count == 0:
            raise CodecError(f"decoded zero count for key {key!r}")
        if key in counts:
            raise CodecError(f"duplicate key {key!r} in encoded segment")
        counts[key] = count
    return counts


class SegmentCodec(Protocol):
    """Protocol for pluggable segment encodings."""

    def encoded_size(self, counts: Mapping[Any, int]) -> int: ...

    def encode(self, counts: Mapping[Any, int]) -> bytes: ...


class VarintRLECodec:
    """Default codec: tagged keys + LEB128 counts, concatenated RLE records."""

    def encoded_size(self, counts: Mapping[Any, int]) -> int:
        return rle_encoded_size(counts)

    def encode(self, counts: Mapping[Any, int]) -> bytes:
        return encode_rle(counts)

    def decode(self, data: bytes) -> dict[Any, int]:
        return decode_rle(data)


DEFAULT_CODEC = VarintRLECodec()


def validate_keys_homogeneous(runs: "list[Mapping[Any, int]]") -> None:
    """Ensure all runs use one comparable key type."""
    seen_type: type | None = None
    for run in runs:
        for key in run:
            if isinstance(key, bool):
                kt = bool
            elif isinstance(key, int):
                kt = int
            elif isinstance(key, str):
                kt = str
            else:
                raise TypeError(
                    f"unsupported key type {type(key).__name__!r}; use int or str"
                )
            if seen_type is None:
                seen_type = kt
            elif kt is not seen_type:
                raise TypeError(
                    "all initial runs must use the same key type; "
                    f"found {seen_type.__name__} and {kt.__name__}"
                )
            if seen_type in (int, str):
                continue
