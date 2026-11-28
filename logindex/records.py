"""Splitting a stored shard into record payloads.

A shard is the concatenation of record payloads with the delimiter removed.
Splitting is done front-to-back so that the absolute offset of every record is
known before the index is built.  The delimiter is opaque bytes and may itself
contain zero bytes; only its non-emptiness is required.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence, Tuple

from .errors import IndexFormatError

__all__ = ["Record", "split_records", "reassemble_payloads"]


@dataclass(frozen=True)
class Record:
    """One payload with its absolute offset in the stored shard."""

    payload: bytes
    start: int

    @property
    def length(self) -> int:
        return len(self.payload)


def split_records(shard: bytes, delimiter: bytes = b"\n") -> List[Record]:
    """Split ``shard`` into payloads; the delimiter is dropped.

    A trailing delimiter yields a final empty record, matching the usual
    "line ending terminates a record" convention.
    """
    if not isinstance(shard, (bytes, bytearray, memoryview)):
        raise TypeError("shard must be bytes-like")
    if not isinstance(delimiter, (bytes, bytearray, memoryview)):
        raise TypeError("delimiter must be bytes-like")
    delimiter = bytes(delimiter)
    if not delimiter:
        raise IndexFormatError("delimiter must be non-empty")
    shard = bytes(shard)
    records: List[Record] = []
    cursor = 0
    while True:
        hit = shard.find(delimiter, cursor)
        if hit < 0:
            records.append(Record(shard[cursor:], cursor))
            break
        records.append(Record(shard[cursor:hit], cursor))
        cursor = hit + len(delimiter)
    return records


def reassemble_payloads(records: Sequence[Record]) -> Tuple[List[bytes], int]:
    """Return payloads and the total payload byte count."""
    payloads = [r.payload for r in records]
    return payloads, sum(len(p) for p in payloads)
