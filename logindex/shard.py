"""Per-shard index: record table + FM-index, with record-aware hit filtering.

A shard is stored as ``payload0 + payload1 + ...`` (the delimiter is not part
of the archived bytes).  The index keeps the payload lengths compactly and an
FM-index over the concatenation.  Because matches may run across a record
junction in the concatenation, every hit is validated against the record table
and cross-junction matches are discarded; this is what keeps matches inside a
single record.
"""

from __future__ import annotations

import bisect
import hashlib
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple, Union

from .errors import IndexFormatError, PatternError
from .fm import FMIndex

__all__ = [
    "RecordLocation",
    "Hit",
    "ShardIndex",
    "normalize_pattern",
    "merge_hits",
    "grep_shards",
    "count_shards",
]

PatternElement = Union[int, Iterable[int]]
PatternSpec = Union[bytes, bytearray, Sequence[PatternElement]]


@dataclass(frozen=True, order=True)
class RecordLocation:
    """A hit in record coordinates: record number and byte offset in record."""

    record: int
    offset: int


@dataclass(frozen=True)
class Hit:
    """A located hit together with the number of LF steps used to find it."""

    record: int
    offset: int
    lf_steps: int


def normalize_pattern(pattern: PatternSpec) -> List[List[int]]:
    """Turn a query into a list of finite byte classes.

    ``pattern`` may be ``bytes``/``bytearray`` (a literal) or a sequence whose
    items are either an ``int`` byte or an iterable of candidate bytes (a
    finite character class).  Note that a one-item ``bytes`` is also an
    iterable of ints, so ``[b"x"]`` means "the single byte ``x``" while
    ``[b"xy"]`` means "either ``x`` or ``y``" -- use an ``int`` when you mean a
    literal byte.  Each item consumes exactly one payload byte, so a
    class-valued position still yields a fixed-length match.
    """
    if isinstance(pattern, (bytes, bytearray)):
        elements: List[PatternElement] = list(pattern)
    else:
        elements = list(pattern)
    if not elements:
        raise PatternError("pattern must contain at least one position")
    classes: List[List[int]] = []
    for element in elements:
        if isinstance(element, int):
            values = [element]
        else:
            try:
                values = sorted({int(v) for v in element})
            except TypeError as exc:
                raise TypeError("pattern element must be an int or an iterable of ints") from exc
        if not values:
            raise PatternError("a pattern position has an empty byte class")
        for value in values:
            if not 0 <= value <= 255:
                raise PatternError("pattern bytes must be in range(256)")
        classes.append(values)
    return classes


class ShardIndex:
    """Self-contained index over the payloads of one shard."""

    def __init__(
        self,
        lengths: Sequence[int],
        fm: FMIndex,
        sampling_interval: int,
        checksum: str = "",
        delimiter: bytes = b"\n",
    ) -> None:
        self._lengths: List[int] = [int(v) for v in lengths]
        if any(v < 0 for v in self._lengths):
            raise IndexFormatError("negative record length")
        self.fm = fm
        self.sampling_interval = int(sampling_interval)
        self.checksum = checksum
        self.delimiter = bytes(delimiter)
        self._starts = self._compute_starts()
        self.total = self._starts[-1] if self._starts else 0
        if fm.text_length != self.total:
            raise IndexFormatError("indexed length does not match the record table")

    # -------------------------------------------------------------- building
    @classmethod
    def build(
        cls,
        payloads: Sequence[bytes],
        sampling_interval: int = 32,
        delimiter: bytes = b"\n",
        checksum: str = "",
    ) -> "ShardIndex":
        if sampling_interval < 1:
            raise ValueError("sampling_interval must be >= 1")
        lengths = [len(p) for p in payloads]
        text = b"".join(bytes(p) for p in payloads)
        if checksum == "":
            checksum = hashlib.sha256(text).hexdigest()
        fm = FMIndex.build(text, sampling_interval)
        return cls(lengths, fm, sampling_interval, checksum, delimiter)

    @classmethod
    def from_shard(
        cls,
        shard: bytes,
        delimiter: bytes = b"\n",
        sampling_interval: int = 32,
    ) -> "ShardIndex":
        """Split a stored shard into records and index the payloads."""
        from .records import split_records

        records = split_records(shard, delimiter)
        return cls.build(
            [record.payload for record in records],
            sampling_interval=sampling_interval,
            delimiter=delimiter,
        )

    # --------------------------------------------------------------- access
    def _compute_starts(self) -> List[int]:
        starts = [0] * (len(self._lengths) + 1)
        running = 0
        for i, length in enumerate(self._lengths):
            starts[i] = running
            running += length
        if self._lengths:
            starts[len(self._lengths)] = running
        return starts

    @property
    def record_count(self) -> int:
        return len(self._lengths)

    def lengths(self) -> List[int]:
        return list(self._lengths)

    def starts(self) -> List[int]:
        return list(self._starts)

    def check_checksum(self, concatenated_payloads: bytes) -> bool:
        """Compare the stored digest with a candidate payload concatenation.

        The checksum covers the bytes that were indexed, i.e. the payloads
        concatenated without delimiters -- exactly what ``b"".join(payloads)``
        (or ``split_records(...)`` followed by joining) yields.
        """
        return hashlib.sha256(bytes(concatenated_payloads)).hexdigest() == self.checksum

    def record_of(self, position: int) -> int:
        """Record containing a payload-absolute position."""
        if not 0 <= position < self.total:
            raise IndexFormatError("position outside the shard payload")
        record = bisect.bisect_right(self._starts, position) - 1
        return record

    def to_record_location(self, position: int) -> RecordLocation:
        """Map a payload-absolute position to ``(record, in-record offset)``."""
        record = self.record_of(position)
        return RecordLocation(record, position - self._starts[record])

    def to_payload_position(self, record: int, offset: int) -> int:
        """Map ``(record, offset)`` back to a payload-absolute position."""
        if not 0 <= record < self.record_count:
            raise IndexFormatError("record number out of range")
        if not 0 <= offset <= self._lengths[record]:
            raise IndexFormatError("offset out of range")
        return self._starts[record] + offset

    def _inside_one_record(self, position: int, length: int) -> Optional[RecordLocation]:
        record = self.record_of(position)
        offset = position - self._starts[record]
        if offset + length > self._lengths[record]:
            return None  # runs across a record junction
        return RecordLocation(record, offset)

    # -------------------------------------------------------------- queries
    def count(self, pattern: PatternSpec) -> int:
        """Number of in-record occurrences of ``pattern``."""
        return len(self._search(pattern, with_steps=False))

    def grep(self, pattern: PatternSpec) -> List[RecordLocation]:
        """All in-record occurrences, ordered by ``(record, offset)``."""
        return [
            RecordLocation(hit.record, hit.offset)
            for hit in self._search(pattern, with_steps=False)
        ]

    def locate(self, pattern: PatternSpec) -> List[Hit]:
        """Like :meth:`grep`, but also reports the LF steps per hit."""
        return self._search(pattern, with_steps=True)

    def _search(self, pattern: PatternSpec, with_steps: bool) -> List[Hit]:
        classes = normalize_pattern(pattern)
        length = len(classes)
        seen = set()
        out: List[Hit] = []
        for position, steps in self.fm.positions(classes):
            here = self._inside_one_record(position, length)
            if here is None:
                continue
            key = (here.record, here.offset)
            if key in seen:
                continue
            seen.add(key)
            out.append(Hit(here.record, here.offset, steps))
        out.sort(key=lambda h: (h.record, h.offset))
        return out

    def all_lf_steps(self, pattern: PatternSpec) -> List[int]:
        """Step counts for each hit of ``pattern`` (each at most the interval)."""
        return [hit.lf_steps for hit in self.locate(pattern)]

    # ---------------------------------------------------------- serialization
    def to_dict(self) -> dict:
        from .serialize import encode_lengths

        return {
            "format": "logindex-fm",
            "version": 1,
            "delimiter": self.delimiter.hex(),
            "checksum": self.checksum,
            "sampling_interval": self.sampling_interval,
            "record_count": len(self._lengths),
            "total_length": self.total,
            "lengths_b64": encode_lengths(self._lengths),
            "fm": self.fm.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ShardIndex":
        from .serialize import decode_lengths

        try:
            if data["format"] != "logindex-fm" or int(data["version"]) != 1:
                raise IndexFormatError("unsupported index format or version")
            lengths = decode_lengths(data["lengths_b64"])
            if len(lengths) != int(data["record_count"]):
                raise IndexFormatError("record count does not match the length table")
            fm = FMIndex.from_dict(data["fm"])
            interval = int(data["sampling_interval"])
            if fm.sampling_interval != interval:
                raise IndexFormatError("sampling interval mismatch")
            index = cls(
                lengths,
                fm,
                interval,
                str(data["checksum"]),
                bytes.fromhex(data["delimiter"]),
            )
            if index.total != int(data["total_length"]):
                raise IndexFormatError("total length mismatch")
            return index
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, IndexFormatError):
                raise
            raise IndexFormatError(f"malformed index: {exc}") from exc

    def save(self, path: str) -> None:
        from .serialize import dump_index

        dump_index(self, path)

    @classmethod
    def load(cls, path: str) -> "ShardIndex":
        from .serialize import load_index

        return load_index(path)


def merge_hits(
    groups: Iterable[Tuple[object, Iterable[Union[RecordLocation, Hit]]]],
) -> List[Tuple[object, int, int]]:
    """Stably merge per-shard hits into ``(shard, record, offset)`` order.

    Results are ordered by ``(record, offset)`` and ties keep the input group
    order, so merging is deterministic and stable.  Within one shard an
    identical ``(record, offset)`` is reported once; the same coordinate from a
    different shard is a different occurrence and is kept.
    """
    rows: List[Tuple[object, int, int]] = []
    for shard_id, hits in groups:
        seen = set()
        for item in hits:
            key = (int(item.record), int(item.offset))
            if key in seen:
                continue
            seen.add(key)
            rows.append((shard_id, key[0], key[1]))
    return sorted(rows, key=lambda row: (row[1], row[2]))


def grep_shards(
    indexes: Iterable[Tuple[object, "ShardIndex"]],
    pattern: PatternSpec,
) -> List[Tuple[object, int, int]]:
    """Run ``pattern`` on several shards and merge the hits stably."""
    return merge_hits((shard_id, index.grep(pattern)) for shard_id, index in indexes)


def count_shards(
    indexes: Iterable[Tuple[object, "ShardIndex"]],
    pattern: PatternSpec,
) -> int:
    """Total occurrence count across several shards."""
    return sum(index.count(pattern) for _, index in indexes)
