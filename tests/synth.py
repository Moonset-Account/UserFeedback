"""Synthetic package builder used by the offline unit tests.

Everything is generated in memory from local data; no network or external
fixtures are involved.
"""

from __future__ import annotations

import struct
from typing import Iterable

from reprodiff.catalog import Catalog
from reprodiff.model import CatalogEntry, Package


def u8(value: int) -> bytes:
    return bytes([value & 0xFF])


def u16(value: int, endian: str = "little") -> bytes:
    return struct.pack("<H" if endian == "little" else ">H", value & 0xFFFF)


def u32(value: int, endian: str = "little") -> bytes:
    return struct.pack("<I" if endian == "little" else ">I", value & 0xFFFFFFFF)


def u64(value: int, endian: str = "little") -> bytes:
    return struct.pack("<Q" if endian == "little" else ">Q", value & 0xFFFFFFFFFFFFFFFF)


def encode_int(value: int, width: int, endian: str = "little") -> bytes:
    return int(value).to_bytes(width, byteorder=endian, signed=False)


def pointer(value: int, width: int = 4, endian: str = "little") -> bytes:
    return encode_int(value, width, endian)


class SynthPack:
    """Accumulates objects into one package blob with alignment gaps."""

    def __init__(self, align_fill: bytes = b"\xAA") -> None:
        self.buf = bytearray()
        self.entries: list[CatalogEntry] = []
        self.align_fill = align_fill

    def align(self, alignment: int) -> None:
        if alignment and alignment > 1:
            padding = (-len(self.buf)) % alignment
            if padding:
                self.buf.extend(self.align_fill * padding)

    def add_object(
        self,
        logical_id: int,
        payload: bytes,
        alignment: int = 1,
        name: str | None = None,
    ) -> int:
        """Append ``payload`` as a new object; return its physical offset."""
        self.align(alignment)
        offset = len(self.buf)
        self.buf.extend(payload)
        self.entries.append(CatalogEntry(logical_id, offset, len(payload), name))
        return offset

    def add_catalog_entry(
        self,
        logical_id: int,
        offset: int,
        size: int,
        name: str | None = None,
    ) -> CatalogEntry:
        """Add a directory entry pointing at an existing physical range."""
        entry = CatalogEntry(logical_id, offset, size, name)
        self.entries.append(entry)
        return entry

    def patch(self, absolute_offset: int, data: bytes) -> None:
        end = absolute_offset + len(data)
        if end > len(self.buf):
            raise IndexError(f"patch [{absolute_offset}:{end}) outside buffer of size {len(self.buf)}")
        self.buf[absolute_offset:end] = data

    def patch_u32(self, absolute_offset: int, value: int, endian: str = "little") -> None:
        self.patch(absolute_offset, u32(value, endian))

    def package(self, label: str = "") -> Package:
        return Package(bytes(self.buf), Catalog(self.entries), label=label)

    @property
    def size(self) -> int:
        return len(self.buf)


def make_layout(specs_by_object: dict[int, Iterable[dict]]):
    """Build a :class:`~reprodiff.spec.Layout` from plain dicts."""
    from reprodiff.spec import Layout, field_spec_from_dict

    return Layout(
        {
            object_id: tuple(field_spec_from_dict(dict(spec))[0] for spec in specs)
            for object_id, specs in specs_by_object.items()
        }
    )
