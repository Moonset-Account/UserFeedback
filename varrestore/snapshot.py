"""Snapshot of a paused process: registers and gapped memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .bitutils import Endianness, assemble_bytes, byte_known_mask, parse_hex_bytes


DEFAULT_REGISTER_WIDTH = 64


@dataclass(frozen=True)
class MemoryChunk:
    """A contiguous, known-readable run of memory starting at ``start``."""

    start: int
    data: bytes

    @property
    def end(self) -> int:
        """Exclusive end address."""
        return self.start + len(self.data)


class MemoryMap:
    """Byte-addressable memory with explicit gaps.

    Only bytes added through :meth:`add` / :meth:`add_chunk` / construction are
    considered readable; every other address is a hole.  Reads never raise on
    holes: they return the assembled value (missing bytes read as zero) together
    with an LSB-first known-bit mask describing exactly which bits came from
    present bytes.
    """

    def __init__(self, chunks: Iterable[MemoryChunk] | None = None) -> None:
        self._bytes: dict[int, int] = {}
        if chunks:
            for chunk in chunks:
                self.add_chunk(chunk)

    # -- construction -----------------------------------------------------
    def add_chunk(self, chunk: MemoryChunk) -> "MemoryMap":
        # Chunks are normally disjoint; if they overlap, later bytes overwrite
        # earlier ones (the snapshot map is byte-addressable storage).
        for i, byte in enumerate(chunk.data):
            self._bytes[chunk.start + i] = byte
        return self

    def add(self, start: int, data: bytes | str | list[int]) -> "MemoryMap":
        return self.add_chunk(MemoryChunk(start=start, data=parse_hex_bytes(data)))

    @classmethod
    def from_byte_map(cls, mapping: Mapping[int, int]) -> "MemoryMap":
        mem = cls()
        for addr, byte in mapping.items():
            mem._bytes[int(addr)] = int(byte) & 0xFF
        return mem

    @property
    def addresses(self) -> tuple[int, ...]:
        return tuple(sorted(self._bytes))

    def has_byte(self, address: int) -> bool:
        return address in self._bytes

    def byte(self, address: int) -> int | None:
        return self._bytes.get(address)

    # -- reading ----------------------------------------------------------
    def read(self, address: int, size: int, endianness: Endianness) -> "MemoryRead":
        """Read ``size`` bytes at ``address``.

        Returns a :class:`MemoryRead` with the folded integer and a known-bit
        mask over ``size * 8`` LSB-numbered bits.  Missing bytes contribute
        zero value bits and zero mask bits (i.e. they are holes).
        """
        if size < 0:
            raise ValueError(f"memory read size must be non-negative, got {size}")
        raw = bytearray(size)
        known: list[bool] = []
        for i in range(size):
            byte = self._bytes.get(address + i)
            if byte is None:
                known.append(False)
            else:
                raw[i] = byte
                known.append(True)
        value = assemble_bytes(bytes(raw), endianness)
        known_mask = byte_known_mask(known, size, endianness)
        return MemoryRead(value=value, known_mask=known_mask, size=size,
                          address=address, known_bytes=tuple(known))

    def ranges(self) -> list[MemoryChunk]:
        """Coalesce present bytes into maximal contiguous chunks."""
        if not self._bytes:
            return []
        ordered = sorted(self._bytes.items())
        chunks: list[MemoryChunk] = []
        start, prev_addr = ordered[0][0], ordered[0][0]
        data = bytearray([ordered[0][1]])
        for addr, byte in ordered[1:]:
            if addr == prev_addr + 1:
                data.append(byte)
            else:
                chunks.append(MemoryChunk(start=start, data=bytes(data)))
                start, data = addr, bytearray([byte])
            prev_addr = addr
        chunks.append(MemoryChunk(start=start, data=bytes(data)))
        return chunks

    def __len__(self) -> int:
        return len(self._bytes)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        ranges = ", ".join(f"[0x{c.start:x},0x{c.end:x})" for c in self.ranges())
        return f"MemoryMap({len(self._bytes)} bytes; ranges={ranges})"


@dataclass(frozen=True)
class MemoryRead:
    value: int
    known_mask: int
    size: int
    address: int
    known_bytes: tuple[bool, ...]


class RegisterFile:
    """Named registers with optional per-register widths in bits.

    Register bit numbering is LSB-first; a register of width ``w`` exposes
    bits ``0..w-1``.  Names are matched exactly (callers control the table).
    """

    def __init__(
        self,
        values: Mapping[str, int] | None = None,
        widths: Mapping[str, int] | None = None,
        default_width: int = DEFAULT_REGISTER_WIDTH,
    ) -> None:
        self._values: dict[str, int] = dict(values or {})
        self._widths: dict[str, int] = dict(widths or {})
        self.default_width = default_width

    def set(self, name: str, value: int, width: int | None = None) -> "RegisterFile":
        self._values[name] = int(value)
        if width is not None:
            self._widths[name] = int(width)
        return self

    def width_of(self, name: str) -> int:
        return self._widths.get(name, self.default_width)

    def read(self, name: str) -> tuple[int, int] | None:
        """Return ``(unsigned_value, width_bits)`` or ``None`` if absent."""
        if name not in self._values:
            return None
        width = self.width_of(name)
        value = self._values[name] & ((1 << width) - 1) if width > 0 else self._values[name]
        return value, width

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._values))

    def __contains__(self, name: object) -> bool:
        return name in self._values

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"RegisterFile({self._values!r}, widths={self._widths!r})"


@dataclass
class Snapshot:
    """Everything the debugger captured at the paused instruction."""

    registers: RegisterFile = field(default_factory=RegisterFile)
    memory: MemoryMap = field(default_factory=MemoryMap)
    endianness: Endianness = Endianness.LITTLE

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "Snapshot":
        from .loader import snapshot_from_dict  # local import avoids cycle

        return snapshot_from_dict(data)
