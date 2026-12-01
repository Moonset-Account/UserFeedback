"""Compact fixed-layout binary codec for :class:`SummaryMessage`.

Layout (all integers little-endian)::

    magic              4 bytes  b"SR01"
    version            1 byte   = 1
    round_id_len       uint16
    round_id           utf-8 bytes
    fingerprint        16 bytes ASCII (config fingerprint)
    cells_per_bucket   uint16

    repeated for each bucket until end of message:
      bucket           uint16
      cell_count       uint16
      candidate_count  uint32
      list_bitset      ceil(candidate_count / 8) bytes
      repeated cell_count times:
        count          int64
        id_xor         uint64
        check_xor      uint64

For a fixed round configuration and candidate roster the encoded length is
independent of how many ids are actually confirmed -- the exchanged summary
is fixed-size with respect to the reconciled set cardinality.
"""

from __future__ import annotations

import struct

from .celltable import Cell
from .digest import ListDigest
from .errors import CodecError
from .hashing import MASK64
from .messages import BucketSummary, SummaryMessage

MAGIC = b"SR01"
VERSION = 1
_FP_LEN = 16


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise CodecError(
                f"short summary payload at offset {self.pos}: need {n} bytes, "
                f"have {len(self.data) - self.pos}"
            )
        chunk = self.data[self.pos : self.pos + n]
        self.pos += n
        return chunk

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return int.from_bytes(self.take(2), "little", signed=False)

    def u32(self) -> int:
        return int.from_bytes(self.take(4), "little", signed=False)

    def u64(self) -> int:
        return int.from_bytes(self.take(8), "little", signed=False)

    def i64(self) -> int:
        return int.from_bytes(self.take(8), "little", signed=True)


def encode_summary(summary: SummaryMessage) -> bytes:
    fp = summary.config_fingerprint
    if not isinstance(fp, str) or len(fp) != _FP_LEN:
        raise CodecError(f"config fingerprint must be {_FP_LEN} ascii chars, got {fp!r}")
    fp_bytes = fp.encode("ascii")

    round_bytes = summary.round_id.encode("utf-8")
    if len(round_bytes) > 0xFFFF:
        raise CodecError("round_id too long for uint16 length prefix")

    out = bytearray()
    out += MAGIC
    out.append(VERSION)
    out += struct.pack("<H", len(round_bytes))
    out += round_bytes
    out += fp_bytes
    out += struct.pack("<H", int(summary.cells_per_bucket))

    for bucket_summary in summary.buckets:
        ld = bucket_summary.list_digest
        if ld is None:
            raise CodecError(f"bucket {bucket_summary.bucket} has no list digest")
        if ld.round_id != summary.round_id:
            raise CodecError("list digest round_id does not match summary round_id")
        if ld.bucket != bucket_summary.bucket:
            raise CodecError("list digest bucket does not match bucket summary")
        if len(bucket_summary.cells) > 0xFFFF:
            raise CodecError("too many cells in one bucket for uint16")
        out += struct.pack(
            "<HHI",
            int(bucket_summary.bucket),
            len(bucket_summary.cells),
            ld.candidate_count,
        )
        out += ld.bitset_bytes()
        for cell in bucket_summary.cells:
            if not -(1 << 63) <= cell.count < (1 << 63):
                raise CodecError(f"cell count {cell.count} outside int64 range")
            out += struct.pack(
                "<qQQ",
                int(cell.count),
                int(cell.id_xor) & MASK64,
                int(cell.check_xor) & MASK64,
            )
    return bytes(out)


def decode_summary(data: bytes) -> SummaryMessage:
    if not isinstance(data, (bytes, bytearray)):
        raise CodecError("summary payload must be bytes")
    reader = _Reader(bytes(data))
    if reader.take(len(MAGIC)) != MAGIC:
        raise CodecError("bad summary magic")
    version = reader.u8()
    if version != VERSION:
        raise CodecError(f"unsupported summary codec version {version}")

    round_len = reader.u16()
    round_id = reader.take(round_len).decode("utf-8")
    fingerprint = reader.take(_FP_LEN).decode("ascii")
    cells_per_bucket = reader.u16()

    buckets: list[BucketSummary] = []
    while reader.pos < len(reader.data):
        bucket = reader.u16()
        cell_count = reader.u16()
        candidate_count = reader.u32()
        bitset_len = (candidate_count + 7) // 8
        bitset = reader.take(bitset_len)
        list_digest = ListDigest.from_bitset(round_id, bucket, candidate_count, bitset)
        cells: list[Cell] = []
        for _ in range(cell_count):
            count = reader.i64()
            id_xor = reader.u64()
            check_xor = reader.u64()
            cells.append(Cell(count=count, id_xor=id_xor, check_xor=check_xor))
        buckets.append(BucketSummary(bucket=bucket, cells=cells, list_digest=list_digest))

    if not buckets:
        raise CodecError("summary contains no buckets")
    return SummaryMessage(
        round_id=round_id,
        config_fingerprint=fingerprint,
        buckets=buckets,
        cells_per_bucket=cells_per_bucket,
    )


def summary_fixed_size(
    *,
    round_id_len: int,
    num_buckets: int,
    cells_per_bucket: int,
    candidate_counts: list[int],
) -> int:
    """Compute the encoded length for a given round roster / config."""
    total = 4 + 1 + 2 + round_id_len + _FP_LEN + 2
    for count in candidate_counts:
        total += 2 + 2 + 4 + (count + 7) // 8 + cells_per_bucket * 24
    return total
