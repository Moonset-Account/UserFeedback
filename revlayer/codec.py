"""Tight packing for floor-division remainders.

Division convention (identical to Python): for a positive divisor ``d`` and
any integer ``a`` (including negative ``a``),

    q = a // d,  r = a - q * d = a % d,

so ``a = q*d + r`` and ``0 <= r < d``.  The remainder is therefore a digit
with radix (base) ``d``.

Packing format (``"radix-tight bit packing"``)
----------------------------------------------
* Digit ``j`` has radix ``d_j`` and is stored in the smallest fixed-width
  bit field that represents every value in ``[0, d_j)``:
  ``w_j = ceil(log2(d_j)) = (d_j - 1).bit_length()`` bits.  ``d == 1``
  gives ``w == 0`` (the only remainder is ``0`` and needs no bytes).
* Digits are concatenated in component order as one little-endian bit
  stream: the first digit occupies the low bits of the first byte, and so
  on, with no padding between digits.  Only the final byte may carry unused
  bits.  The packed length is exactly ``ceil(sum(w_j) / 8)`` bytes.
* A single radix (the common divisor of a division layer) may be passed for
  every digit, or a per-digit sequence of radices for mixed divisors.

Truncation
----------
``unpack_remainders`` never reads past the bytes it is given.  If the blob is
truncated it decodes the longest prefix of *complete* digits
(``recovered``) and marks ``truncated=True``; with ``strict=True`` it raises
:class:`~revlayer.errors.TruncatedCacheError` carrying the provable count.
The remaining partial bits of a cut digit are discarded rather than
fabricated.

:class:`CacheBuffer` concatenates per-sample record blobs with an explicit
offset/length index.  Every decode is bounded to one record's own slice
``data[offset:offset+length]``; a truncated batch buffer can therefore never
cause bytes from a neighbouring sample's record to be filled in.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Hashable, Sequence

from .errors import CacheError, TruncatedCacheError

__all__ = [
    "radix_width",
    "check_radix",
    "normalize_radices",
    "pack_remainders",
    "unpack_remainders",
    "UnpackedRemainders",
    "CacheEntry",
    "CacheBuffer",
    "build_cache_buffer",
]

RadixSpec = "int | Sequence[int]"


def check_radix(radix: int) -> int:
    """Validate and return a positive integer radix."""
    if isinstance(radix, bool) or not isinstance(radix, int):
        raise TypeError(f"radix must be a positive int, got {type(radix).__name__}")
    if radix < 1:
        raise ValueError(f"radix must be >= 1, got {radix}")
    return radix


def radix_width(radix: int) -> int:
    """Bit width of a fixed field holding digits ``0 .. radix-1``."""
    return (check_radix(radix) - 1).bit_length()


def normalize_radices(radix: RadixSpec, count: int) -> tuple[int, ...]:
    """Return one validated radix per digit position."""
    if count < 0:
        raise ValueError("count must be non-negative")
    if isinstance(radix, int) and not isinstance(radix, bool):
        d = check_radix(radix)
        return (d,) * count
    try:
        radices = tuple(radix)  # type: ignore[arg-type]
    except TypeError as exc:  # pragma: no cover - defensive
        raise TypeError("radix must be an int or a sequence of ints") from exc
    if len(radices) != count:
        raise ValueError(
            f"radix sequence has {len(radices)} entries but there are {count} digits"
        )
    return tuple(check_radix(d) for d in radices)


def pack_remainders(remainders: Sequence[int], radix: RadixSpec) -> bytes:
    """Pack remainder digits tightly into bytes.

    ``remainders[j]`` must satisfy ``0 <= remainders[j] < radices[j]``.
    """
    digits = tuple(int(r) for r in remainders)
    radices = normalize_radices(radix, len(digits))
    for pos, (value, d) in enumerate(zip(digits, radices)):
        if value < 0 or value >= d:
            raise ValueError(
                f"remainder at position {pos} is {value!r}, outside [0, {d}) "
                f"for radix/divisor {d}"
            )

    out = bytearray()
    accumulator = 0
    bits = 0
    for value, d in zip(digits, radices):
        width = radix_width(d)
        accumulator |= value << bits
        bits += width
        while bits >= 8:
            out.append(accumulator & 0xFF)
            accumulator >>= 8
            bits -= 8
    if bits > 0:
        out.append(accumulator & 0xFF)
    return bytes(out)


@dataclass(frozen=True)
class UnpackedRemainders:
    """Result of decoding a (possibly truncated) remainder blob."""

    digits: tuple[int, ...]
    """The provably complete digits, in component order (a prefix)."""
    expected: int
    """Number of digits the original record was supposed to contain."""
    recovered: int
    """Number of complete digits actually recoverable."""
    radices: tuple[int, ...]
    """Radix of every expected digit (aligned with ``expected``)."""
    truncated: bool
    """True when ``recovered < expected``."""
    available_bits: int
    """Total bits present in the supplied blob."""
    used_bits: int
    """Bits consumed by the recovered prefix."""

    @property
    def complete(self) -> bool:
        return self.recovered == self.expected


def _provable_prefix(radices: Sequence[int], available_bits: int) -> tuple[int, int]:
    used = 0
    count = 0
    for d in radices:
        width = radix_width(d)
        if used + width <= available_bits:
            used += width
            count += 1
        else:
            break
    return count, used


def unpack_remainders(
    blob: bytes,
    count: int,
    radix: RadixSpec,
    *,
    strict: bool = False,
) -> UnpackedRemainders:
    """Decode a record blob, returning the longest provable digit prefix.

    The blob is treated as one record's own bytes; no bytes beyond it are
    ever accessed.  Set ``strict=True`` to raise
    :class:`TruncatedCacheError` when the blob cannot hold all ``count``
    digits.
    """
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise TypeError("blob must be bytes-like")
    blob = bytes(blob)
    radices = normalize_radices(radix, count)
    available_bits = len(blob) * 8
    recovered, used_bits = _provable_prefix(radices, available_bits)

    digits: list[int] = []
    cursor = 0
    for j in range(recovered):
        width = radix_width(radices[j])
        value = 0
        for bit_in_field in range(width):
            bit_pos = cursor + bit_in_field
            if (blob[bit_pos >> 3] >> (bit_pos & 7)) & 1:
                value |= 1 << bit_in_field
        digits.append(value)
        cursor += width

    truncated = recovered < count
    result = UnpackedRemainders(
        digits=tuple(digits),
        expected=count,
        recovered=recovered,
        radices=radices,
        truncated=truncated,
        available_bits=available_bits,
        used_bits=used_bits,
    )
    if strict and truncated:
        required_bits = sum(radix_width(d) for d in radices)
        raise TruncatedCacheError(
            f"truncated remainder cache: {recovered}/{count} digits provably "
            f"present ({used_bits}/{required_bits} bits)",
            expected=count,
            recovered=recovered,
            radices=radices,
            available_bits=available_bits,
            required_bits=required_bits,
        )
    return result


@dataclass(frozen=True)
class CacheEntry:
    """Index entry for one sample's record inside a :class:`CacheBuffer`."""

    sample_id: Hashable
    layer_index: int
    offset: int
    length: int
    count: int
    radices: tuple[int, ...]

    @property
    def end(self) -> int:
        return self.offset + self.length


class CacheBuffer:
    """A contiguous tight cache for one layer across a (reordered) batch.

    ``data`` is the concatenation of per-sample packed record blobs in the
    batch order.  ``entries`` carries the explicit boundary index.  Decoding
    an entry slices exactly ``data[entry.offset:entry.end]`` (or the same
    range of a caller-supplied, possibly truncated buffer), so a cut cache
    can only expose that record's surviving prefix.
    """

    def __init__(
        self,
        data: bytes,
        entries: Sequence[CacheEntry],
        *,
        layer_index: int = -1,
        name: str = "",
    ) -> None:
        self.data = bytes(data)
        self.entries: tuple[CacheEntry, ...] = tuple(entries)
        self.layer_index = layer_index
        self.name = name
        self._by_sample: dict[Hashable, CacheEntry] = {}
        for entry in self.entries:
            if entry.sample_id in self._by_sample:
                raise CacheError(f"duplicate sample_id {entry.sample_id!r} in cache buffer")
            if entry.offset < 0 or entry.length < 0:
                raise CacheError("cache entry offset/length must be non-negative")
            if entry.end > len(self.data):
                raise CacheError(
                    f"entry for {entry.sample_id!r} spans [{entry.offset}:{entry.end}) "
                    f"but buffer is only {len(self.data)} bytes"
                )
            self._by_sample[entry.sample_id] = entry

    def __len__(self) -> int:
        return len(self.data)

    def __contains__(self, sample_id: Hashable) -> bool:
        return sample_id in self._by_sample

    def entry_for(self, sample_id: Hashable) -> CacheEntry:
        try:
            return self._by_sample[sample_id]
        except KeyError as exc:
            raise CacheError(f"no cache entry for sample {sample_id!r}") from exc

    def record_bytes(
        self, sample_id: Hashable, *, data: "bytes | None" = None
    ) -> bytes:
        """Return this sample's own record bytes from ``data`` (default: self)."""
        entry = self.entry_for(sample_id)
        buf = self.data if data is None else bytes(data)
        # Plain slicing clamps at the buffer end: a truncated outer buffer
        # yields exactly the surviving prefix of THIS record.
        return buf[entry.offset : entry.end]

    def decode(
        self,
        sample_id: Hashable | CacheEntry,
        *,
        data: "bytes | None" = None,
        strict: bool = False,
    ) -> UnpackedRemainders:
        """Decode one sample's record, bounded to its indexed byte range."""
        entry = sample_id if isinstance(sample_id, CacheEntry) else self.entry_for(sample_id)
        buf = self.data if data is None else bytes(data)
        # Slicing [offset:end] is exactly this record's region; Python clamps
        # the end at a truncated outer buffer, yielding only its surviving
        # prefix and never any neighbouring record's bytes.
        view = buf[entry.offset : entry.end]
        return unpack_remainders(view, entry.count, entry.radices, strict=strict)

    def decode_all(
        self, *, data: "bytes | None" = None, strict: bool = False
    ) -> dict[Hashable, UnpackedRemainders]:
        return {
            entry.sample_id: self.decode(entry, data=data, strict=strict)
            for entry in self.entries
        }

    def manifest(self) -> list[dict[str, Any]]:
        return [
            {
                "sample_id": e.sample_id,
                "layer_index": e.layer_index,
                "offset": e.offset,
                "length": e.length,
                "count": e.count,
                "radices": list(e.radices),
            }
            for e in self.entries
        ]


def build_cache_buffer(
    layer_index: int,
    items: Sequence[tuple[Hashable, bytes]],
    count: int,
    radix: RadixSpec,
    *,
    name: str = "",
) -> CacheBuffer:
    """Concatenate ``(sample_id, packed_blob)`` items into a :class:`CacheBuffer`.

    The caller supplies the digit count and radix layout shared by every
    record of the layer (the layer specification is identical for all
    samples).  Offsets are assigned in ``items`` order, which should follow
    the current batch order.
    """
    radices = normalize_radices(radix, count)
    chunks: list[bytes] = []
    entries: list[CacheEntry] = []
    offset = 0
    for sample_id, blob in items:
        blob = bytes(blob)
        entries.append(
            CacheEntry(
                sample_id=sample_id,
                layer_index=layer_index,
                offset=offset,
                length=len(blob),
                count=count,
                radices=radices,
            )
        )
        chunks.append(blob)
        offset += len(blob)
    return CacheBuffer(b"".join(chunks), entries, layer_index=layer_index, name=name)
