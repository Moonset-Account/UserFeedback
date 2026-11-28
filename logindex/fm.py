"""Suffix-array backed FM-index (last-column transform + sampled suffixes).

Each indexed block is ``text + sentinel`` where ``sentinel`` is a symbol
smaller than every byte.  The block stores:

* the Burrows-Wheeler last column ``L`` (one byte per text byte plus the
  sentinel placeholder);
* the rank of the sentinel row, needed to keep the sentinel out of every
  character count;
* a sampled suffix array: the rank and text position of every suffix whose
  position is a multiple of ``sampling_interval``.

Rank tables (``C`` and the occurrence checkpoints) are derived from ``L`` when
an index is loaded, so the serialized form stays small.  Locating a rank walks
the LF mapping; because positions divisible by ``sampling_interval`` are
sampled, at most ``sampling_interval - 1`` LF steps are needed per hit.

The sentinel is never treated as a byte: NUL is an ordinary payload byte and is
counted separately from the sentinel placeholder.
"""

from __future__ import annotations

import base64
import zlib
from typing import Dict, Iterable, List, Sequence, Tuple

from .errors import IndexFormatError

SENTINEL = -1
OCC_BLOCK = 32

__all__ = ["FMIndex", "suffix_array"]


def suffix_array(sequence: Sequence[int]) -> List[int]:
    """Prefix-doubling suffix array of ``sequence`` (all values distinct-ish)."""
    n = len(sequence)
    if n == 0:
        return []
    order = sorted(range(n), key=sequence.__getitem__)
    rank = [0] * n
    classes = 0
    for i, pos in enumerate(order):
        if i and sequence[pos] != sequence[order[i - 1]]:
            classes += 1
        rank[pos] = classes
    k = 1
    while classes < n - 1 and k < n:
        order.sort(key=lambda i: (rank[i], rank[i + k] if i + k < n else -1))
        new_rank = [0] * n
        current = -1
        previous: object = None
        for pos in order:
            key = (rank[pos], rank[pos + k] if pos + k < n else -1)
            if key != previous:
                current += 1
                previous = key
            new_rank[pos] = current
        rank = new_rank
        classes = current
        k <<= 1
    return order


class FMIndex:
    """Immutable FM-index over one byte block."""

    def __init__(
        self,
        text_length: int,
        bwt: bytes,
        sentinel_rank: int,
        samples: Sequence[Tuple[int, int]],
        sampling_interval: int,
    ) -> None:
        if sampling_interval < 1:
            raise ValueError("sampling_interval must be >= 1")
        self.text_length = int(text_length)
        self._n = self.text_length + 1
        self.bwt = bytes(bwt)
        self.sentinel_rank = int(sentinel_rank)
        self.sampling_interval = int(sampling_interval)
        self.samples: Dict[int, int] = {int(r): int(p) for r, p in samples}
        self._validate()
        self._counts = self._derive_counts()
        prefix = 1  # the sentinel sorts before every byte
        self._C = [0] * 256
        for value in range(256):
            self._C[value] = prefix
            prefix += self._counts.get(value, 0)
        self._build_checkpoints()

    # ------------------------------------------------------------- building
    @classmethod
    def build(cls, text: bytes, sampling_interval: int = 32) -> "FMIndex":
        if sampling_interval < 1:
            raise ValueError("sampling_interval must be >= 1")
        n = len(text)
        sequence = list(text) + [SENTINEL]
        sa = suffix_array(sequence)
        # The row whose BWT cell holds the sentinel is the row of the suffix
        # starting at text position 0: its predecessor is the sentinel.
        sentinel_rank = sa.index(0)
        bwt = bytes(0 if symbol < 0 else symbol for symbol in
                    (sequence[(pos - 1) % (n + 1)] for pos in sa))
        samples = [
            (rank, pos)
            for rank, pos in enumerate(sa)
            if pos < n and pos % sampling_interval == 0
        ]
        return cls(n, bwt, sentinel_rank, samples, sampling_interval)

    def _build_checkpoints(self) -> None:
        blocks = (self._n + OCC_BLOCK - 1) // OCC_BLOCK
        self._checkpoints: Dict[int, List[int]] = {
            symbol: [0] * (blocks + 1) for symbol in self._counts
        }
        counters = {symbol: 0 for symbol in self._counts}
        for i, symbol in enumerate(self.bwt):
            if i % OCC_BLOCK == 0:
                block = i // OCC_BLOCK
                for c in counters:
                    self._checkpoints[c][block] = counters[c]
            if symbol in counters and i != self.sentinel_rank:
                counters[symbol] += 1
        for c in counters:
            self._checkpoints[c][blocks] = counters[c]

    # --------------------------------------------------------------- access
    def occ(self, symbol: int, end: int) -> int:
        """Occurrences of ``symbol`` in ``bwt[:end]``, sentinel excluded."""
        if end <= 0:
            return 0
        if end > self._n:
            end = self._n
        block = end // OCC_BLOCK
        table = self._checkpoints.get(symbol)
        base = table[block] if table is not None else 0
        start = block * OCC_BLOCK
        count = self.bwt.count(symbol, start, end)
        if symbol == 0 and start <= self.sentinel_rank < end:
            count -= 1  # the sentinel is stored as a zero placeholder
        return base + count

    def cumulative(self, symbol: int) -> int:
        return self._C[symbol]

    def lf(self, rank: int) -> int:
        if rank == self.sentinel_rank:
            return 0
        symbol = self.bwt[rank]
        return self._C[symbol] + self.occ(symbol, rank)

    def locate(self, rank: int) -> Tuple[int, int]:
        """Return ``(text position, LF steps)`` for a suffix-array rank.

        Positions are sampled at multiples of ``sampling_interval`` and the LF
        map walks positions back by one, so a real hit needs at most
        ``sampling_interval - 1`` steps.
        """
        if not 0 <= rank < self._n:
            raise IndexFormatError("rank out of range")
        steps = 0
        while rank not in self.samples:
            if rank == 0:  # the empty suffix; never a byte-pattern hit
                return self.text_length, steps
            rank = self.lf(rank)
            steps += 1
            if steps >= self.sampling_interval:
                raise IndexFormatError("sampled suffix array is inconsistent")
        position = self.samples[rank] + steps
        return position, steps

    # -------------------------------------------------------------- queries
    def search(self, elements: Sequence[object]) -> List[Tuple[int, int]]:
        """Backward search over elements that are bytes or byte sets.

        Each element is an ``int`` byte or an iterable of candidate bytes (a
        finite character class).  Returns disjoint ``[start, end)`` rank
        intervals; class alternatives that overlap collapse into one interval,
        so locating the interval reports every position exactly once.
        """
        intervals: List[Tuple[int, int]] = [(0, self._n)]
        for element in reversed(list(elements)):
            symbols: Iterable[int]
            if isinstance(element, int):
                symbols = (element,)
            else:
                symbols = sorted({int(v) for v in element})
            if not symbols:
                return []
            for symbol in symbols:
                if not 0 <= symbol <= 255:
                    raise IndexFormatError("query byte out of range")
            next_intervals: List[Tuple[int, int]] = []
            for low, high in intervals:
                for symbol in symbols:
                    c = self._C[symbol]
                    start = c + self.occ(symbol, low)
                    end = c + self.occ(symbol, high)
                    if start < end:
                        next_intervals.append((start, end))
            if not next_intervals:
                return []
            intervals = _merge_intervals(next_intervals)
        return intervals

    def count(self, elements: Sequence[object]) -> int:
        return sum(end - start for start, end in self.search(elements))

    def positions(self, elements: Sequence[object]) -> List[Tuple[int, int]]:
        """All ``(position, lf_steps)`` for the elements, sorted by position."""
        found: List[Tuple[int, int]] = []
        for low, high in self.search(elements):
            for rank in range(low, high):
                found.append(self.locate(rank))
        found.sort()
        return found

    # -------------------------------------------------------- serialization
    def to_dict(self) -> dict:
        raw = zlib.compress(self.bwt, 9)
        return {
            "length": self.text_length,
            "sentinel_rank": self.sentinel_rank,
            "sampling_interval": self.sampling_interval,
            "bwt_zlib_b64": base64.b64encode(raw).decode("ascii"),
            "samples": [[rank, pos] for rank, pos in sorted(self.samples.items())],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FMIndex":
        try:
            raw = base64.b64decode(data["bwt_zlib_b64"].encode("ascii"), validate=True)
            bwt = zlib.decompress(raw)
            samples = [(int(r), int(p)) for r, p in data["samples"]]
            return cls(
                int(data["length"]),
                bwt,
                int(data["sentinel_rank"]),
                samples,
                int(data["sampling_interval"]),
            )
        except (KeyError, TypeError, ValueError, zlib.error) as exc:
            raise IndexFormatError(f"malformed FM block: {exc}") from exc

    # ------------------------------------------------------------ internals
    def _derive_counts(self) -> Dict[int, int]:
        counts: Dict[int, int] = {}
        for value in self.bwt:
            counts[value] = counts.get(value, 0) + 1
        counts[0] = counts.get(0, 0) - 1  # sentinel placeholder
        if counts[0] <= 0:
            del counts[0]
        return counts

    def _validate(self) -> None:
        if self.text_length < 0:
            raise IndexFormatError("negative block length")
        if len(self.bwt) != self._n:
            raise IndexFormatError("BWT length does not match block length")
        if not 0 <= self.sentinel_rank < self._n:
            raise IndexFormatError("sentinel rank out of range")
        if self.bwt[self.sentinel_rank] != 0:
            raise IndexFormatError("sentinel placeholder is corrupted")
        for rank, position in self.samples.items():
            if not 1 <= rank < self._n:
                raise IndexFormatError("sampled rank out of range")
            if not 0 <= position < self.text_length:
                raise IndexFormatError("sampled position out of range")
            if position % self.sampling_interval != 0:
                raise IndexFormatError("sampled position violates the interval")

    @property
    def counts(self) -> Dict[int, int]:
        return dict(self._counts)


def _merge_intervals(intervals: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    if not intervals:
        return []
    intervals.sort()
    merged = [intervals[0]]
    for start, end in intervals[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            if end > last_end:
                merged[-1] = (last_start, end)
        else:
            merged.append((start, end))
    return merged
