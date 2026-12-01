"""Storage-engine page encoder.

Encodes a small symbol stream into a sequence of independently decodable
pages.  Each page is laid out as::

    [ page header ][ data codewords ][ reserved control word ][ zero padding ]

Page format
-----------
* Symbols are numbered ``0..7`` (at most eight kinds); the numbered code
  table therefore always has eight entries.  Symbols that do not occur in a
  page get code length ``0``.
* **Page header**: the eight code lengths, in symbol-number order, are
  written as *maximal runs*.  Each run is a 3-bit code-length value followed
  by a 3-bit ``run_length - 1`` field (so a run covers 1..8 table entries).
  The decoder knows the numbered table holds eight symbols, so it keeps
  reading 6-bit run groups until the accumulated run lengths cover all eight
  entries; that is where the header ends.
* **Data**: a canonical binary prefix code per page.  Codewords are assigned
  in ``(code length, symbol number)`` order, counting upward from zero.
* **Reserved control word**: the read head reserves consecutive all-ones
  codewords for control markers.  The fixed control word appended after the
  data is the all-ones word of ``max_code_len`` bits.  No data codeword may
  be a prefix of it or have it as a prefix; because data codewords are at
  most ``max_code_len`` bits long, this is equivalent to forbidding any
  all-ones data codeword, which in turn is equivalent to requiring the
  Kraft sum of the data code to be *strictly less than 1* (an incomplete
  code).  The encoder enforces exactly that.
* **Page tail**: after the control word the page is padded with zero bits to
  the next byte boundary, so every page is byte-aligned and the next page
  starts fresh with a new header.

Optimisation
------------
Per page, code lengths are chosen by an exact dynamic program over the
8-entry table that minimises ``data_bits + 6 * runs`` (header bits plus data
bits) subject to the Kraft sum being strictly below 1 and every used length
lying in ``1..max_code_len``.  Whole-stream placement minimises the total
number of bytes (header + data + control + padding per page) over all page
boundaries allowed by the caller-supplied split points and the per-page
symbol cap.

Tie-breaking: among equally cheap length assignments the lexicographically
smallest length table (in symbol-number order) wins, which also yields the
smallest header bytes; among equally long whole-stream encodings the
lexicographically smallest concatenation of page bytes wins.  This makes the
output deterministic when symbol frequencies tie.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple, Optional, Sequence

NUM_SYMBOLS = 8          # symbols are numbered 0..7
MAX_CODE_LEN_LIMIT = 7   # code lengths never exceed 7 bits
RUN_VALUE_BITS = 3       # header: 3-bit code-length value per run
RUN_LENGTH_BITS = 3      # header: 3-bit (run length - 1) per run
HEADER_GROUP_BITS = RUN_VALUE_BITS + RUN_LENGTH_BITS

__all__ = [
    "NUM_SYMBOLS",
    "MAX_CODE_LEN_LIMIT",
    "HEADER_GROUP_BITS",
    "CodePlan",
    "EncodedStream",
    "control_word",
    "header_runs",
    "optimal_code_lengths",
    "canonical_code",
    "encode_page",
    "encode_pages",
    "decode_page",
    "decode_pages",
]


def _check_max_code_len(max_code_len: int) -> int:
    if isinstance(max_code_len, bool) or not isinstance(max_code_len, int):
        raise ValueError("max_code_len must be an integer")
    if not 1 <= max_code_len <= MAX_CODE_LEN_LIMIT:
        raise ValueError(
            f"max_code_len must be in 1..{MAX_CODE_LEN_LIMIT}, got {max_code_len}"
        )
    return max_code_len


def _check_symbol(symbol: int) -> int:
    if isinstance(symbol, bool) or not isinstance(symbol, int):
        raise ValueError(f"symbol {symbol!r} is not an integer")
    if not 0 <= symbol < NUM_SYMBOLS:
        raise ValueError(f"symbol {symbol!r} outside 0..{NUM_SYMBOLS - 1}")
    return symbol


def control_word(max_code_len: int = MAX_CODE_LEN_LIMIT) -> tuple[int, int]:
    """Return the reserved fixed control word as ``(value, nbits)``.

    It is the all-ones word of ``max_code_len`` bits; consecutive all-ones
    codewords are reserved for control markers and never used for data.
    """
    _check_max_code_len(max_code_len)
    return (1 << max_code_len) - 1, max_code_len


def header_runs(lengths: Sequence[int]) -> list[tuple[int, int]]:
    """Maximal runs of the 8-entry code-length table.

    Returns a list of ``(code_length, run_length)`` pairs in symbol-number
    order.  Absent symbols (length 0) take part in runs like any other value.
    """
    lengths = tuple(lengths)
    if len(lengths) != NUM_SYMBOLS:
        raise ValueError(f"length table must have {NUM_SYMBOLS} entries")
    runs: list[tuple[int, int]] = []
    i = 0
    while i < NUM_SYMBOLS:
        j = i
        while j + 1 < NUM_SYMBOLS and lengths[j + 1] == lengths[i]:
            j += 1
        runs.append((lengths[i], j - i + 1))
        i = j + 1
    return runs


class CodePlan(NamedTuple):
    """Code-length assignment for one page."""

    lengths: tuple[int, ...]  # 8 entries, 0 = symbol absent from the page
    data_bits: int            # sum(freq[s] * lengths[s])
    runs: int                 # maximal runs in the length table

    @property
    def header_bits(self) -> int:
        return self.runs * HEADER_GROUP_BITS

    @property
    def cost_bits(self) -> int:
        """Header + data bits, the quantity the optimiser minimises."""
        return self.data_bits + self.header_bits


def optimal_code_lengths(
    freqs: Sequence[int], max_code_len: int = MAX_CODE_LEN_LIMIT
) -> Optional[CodePlan]:
    """Optimal code lengths for one page with the given symbol frequencies.

    ``freqs`` must hold exactly eight non-negative counts (symbols 0..7);
    symbols with count 0 are absent and get length 0.  Returns ``None`` when
    no assignment fits the code-length limit while keeping the Kraft sum
    strictly below 1 (which guarantees no data codeword is prefix-comparable
    with the reserved all-ones control word).

    The minimised quantity is ``data_bits + HEADER_GROUP_BITS * runs``.
    Ties are broken by the lexicographically smallest length table.
    """
    _check_max_code_len(max_code_len)
    freqs = tuple(freqs)
    if len(freqs) != NUM_SYMBOLS:
        raise ValueError(f"freqs must have {NUM_SYMBOLS} entries")
    if any(isinstance(f, bool) or not isinstance(f, int) or f < 0 for f in freqs):
        raise ValueError("freqs must be non-negative integers")
    if not any(freqs):
        raise ValueError("a page must contain at least one symbol")

    unit = 1 << max_code_len  # Kraft unit: length l costs unit >> l
    # DP over the symbol table.  State (prev_len, kraft_used) keeps the best
    # (cost_bits, lengths_so_far); the Kraft sum must stay strictly below 1.
    dp: dict[tuple[int, int], tuple[int, tuple[int, ...]]] = {(-1, 0): (0, ())}
    for s in range(NUM_SYMBOLS):
        choices = range(1, max_code_len + 1) if freqs[s] else (0,)
        ndp: dict[tuple[int, int], tuple[int, tuple[int, ...]]] = {}
        for (prev, kraft), (cost, lens) in dp.items():
            for length in choices:
                nkraft = kraft + (unit >> length if length else 0)
                if nkraft >= unit:  # would collide with the control word
                    continue
                ncost = cost + freqs[s] * length
                if length != prev:
                    ncost += HEADER_GROUP_BITS
                nlens = lens + (length,)
                key = (length, nkraft)
                cur = ndp.get(key)
                if cur is None or (ncost, nlens) < cur:
                    ndp[key] = (ncost, nlens)
        if not ndp:
            return None
        dp = ndp

    _, lengths = min(dp.values(), key=lambda item: (item[0], item[1]))
    data_bits = sum(f * l for f, l in zip(freqs, lengths))
    return CodePlan(lengths, data_bits, len(header_runs(lengths)))


def canonical_code(
    lengths: Sequence[int], max_code_len: int = MAX_CODE_LEN_LIMIT
) -> dict[int, tuple[int, int]]:
    """Canonical prefix code for a length table.

    Codewords are assigned in ``(code length, symbol number)`` order starting
    from zero.  Returns ``{symbol: (codeword_value, codeword_bits)}``.  Raises
    ``ValueError`` if the Kraft sum is not strictly below 1, i.e. the code
    would collide with the reserved all-ones control word.
    """
    _check_max_code_len(max_code_len)
    lengths = tuple(lengths)
    if len(lengths) != NUM_SYMBOLS:
        raise ValueError(f"length table must have {NUM_SYMBOLS} entries")
    if any(l < 0 or l > max_code_len for l in lengths):
        raise ValueError("code lengths must be in 0..max_code_len")
    unit = 1 << max_code_len
    if sum(unit >> l for l in lengths if l) >= unit:
        raise ValueError("code leaves no room for the reserved control word")

    codes: dict[int, tuple[int, int]] = {}
    code = 0
    prev_len = 0
    for length, symbol in sorted((l, s) for s, l in enumerate(lengths) if l > 0):
        code <<= length - prev_len
        codes[symbol] = (code, length)
        code += 1
        prev_len = length
    return codes


class _BitWriter:
    """MSB-first bit writer; pads with zero bits to whole bytes."""

    def __init__(self) -> None:
        self._bits: list[int] = []

    def write(self, value: int, nbits: int) -> None:
        if nbits < 0 or value < 0 or value >= (1 << nbits):
            raise ValueError(f"value {value} does not fit in {nbits} bits")
        for shift in range(nbits - 1, -1, -1):
            self._bits.append((value >> shift) & 1)

    @property
    def nbits(self) -> int:
        return len(self._bits)

    def to_bytes(self) -> bytes:
        bits = list(self._bits)
        while len(bits) % 8:
            bits.append(0)
        out = bytearray()
        for i in range(0, len(bits), 8):
            byte = 0
            for bit in bits[i : i + 8]:
                byte = (byte << 1) | bit
            out.append(byte)
        return bytes(out)


def _frequencies(segment: Sequence[int]) -> tuple[int, ...]:
    freqs = [0] * NUM_SYMBOLS
    for symbol in segment:
        freqs[_check_symbol(symbol)] += 1
    return tuple(freqs)


def _encode_page_with_plan(
    segment: Sequence[int], plan: CodePlan, max_code_len: int
) -> bytes:
    codes = canonical_code(plan.lengths, max_code_len)
    writer = _BitWriter()
    for length, run in header_runs(plan.lengths):
        writer.write(length, RUN_VALUE_BITS)
        writer.write(run - 1, RUN_LENGTH_BITS)
    for symbol in segment:
        value, nbits = codes[symbol]
        writer.write(value, nbits)
    value, nbits = control_word(max_code_len)
    writer.write(value, nbits)
    return writer.to_bytes()


def encode_page(
    segment: Sequence[int], max_code_len: int = MAX_CODE_LEN_LIMIT
) -> bytes:
    """Encode one non-empty symbol segment into a single page."""
    _check_max_code_len(max_code_len)
    segment = list(segment)
    if not segment:
        raise ValueError("a page must hold at least one symbol")
    plan = optimal_code_lengths(_frequencies(segment), max_code_len)
    if plan is None:
        raise ValueError(
            "segment cannot be encoded within the code-length limit"
        )
    return _encode_page_with_plan(segment, plan, max_code_len)


@dataclass
class EncodedStream:
    """Result of :func:`encode_pages`."""

    pages: list[bytes]                 # one byte string per page
    segments: list[tuple[int, int]]    # [start, end) symbol range per page
    total_bytes: int                   # header + data + control + padding


def encode_pages(
    symbols: Sequence[int],
    split_points: Optional[Sequence[int]] = None,
    max_symbols_per_page: Optional[int] = None,
    max_code_len: int = MAX_CODE_LEN_LIMIT,
) -> EncodedStream:
    """Encode a symbol stream into a byte-minimal sequence of pages.

    ``symbols``
        Stream of symbol numbers, each in ``0..7`` (at most eight kinds).
    ``split_points``
        Stream positions where a page boundary is allowed.  ``0`` and
        ``len(symbols)`` are always allowed.  ``None`` means every position.
    ``max_symbols_per_page``
        Maximum number of raw symbols in one page.  ``None`` means unbounded.
    ``max_code_len``
        Code-length limit, at most 7.  The reserved control word is the
        all-ones word of this many bits.

    Returns an :class:`EncodedStream`; raises ``ValueError`` when no feasible
    page partition exists.
    """
    _check_max_code_len(max_code_len)
    symbols = [_check_symbol(s) for s in symbols]
    n = len(symbols)
    if n == 0:
        return EncodedStream([], [], 0)

    if max_symbols_per_page is None:
        max_symbols_per_page = n
    if (
        isinstance(max_symbols_per_page, bool)
        or not isinstance(max_symbols_per_page, int)
        or max_symbols_per_page < 1
    ):
        raise ValueError("max_symbols_per_page must be a positive integer")

    if split_points is None:
        allowed = set(range(n + 1))
    else:
        allowed = {0, n}
        for point in split_points:
            if isinstance(point, bool) or not isinstance(point, int):
                raise ValueError("split points must be integers")
            if not 0 <= point <= n:
                raise ValueError(f"split point {point} outside 0..{n}")
            allowed.add(point)

    # Prefix frequency tables for O(1) segment statistics.
    pref: list[tuple[int, ...]] = [(0,) * NUM_SYMBOLS]
    for symbol in symbols:
        row = list(pref[-1])
        row[symbol] += 1
        pref.append(tuple(row))

    @lru_cache(maxsize=None)
    def page(pos: int, end: int) -> Optional[tuple[int, bytes]]:
        freqs = tuple(pref[end][i] - pref[pos][i] for i in range(NUM_SYMBOLS))
        plan = optimal_code_lengths(freqs, max_code_len)
        if plan is None:
            return None
        page_bytes = _encode_page_with_plan(symbols[pos:end], plan, max_code_len)
        return len(page_bytes), page_bytes

    # dp[pos] = (total_bytes, page_bytes_tuple) for symbols[pos:].
    dp: dict[int, tuple[int, tuple[bytes, ...]]] = {n: (0, ())}
    choice: dict[int, int] = {}
    for pos in sorted(allowed, reverse=True):
        if pos == n:
            continue
        best: Optional[tuple[int, tuple[bytes, ...]]] = None
        best_end = -1
        for end in range(pos + 1, min(n, pos + max_symbols_per_page) + 1):
            if end not in allowed or end not in dp:
                continue
            candidate_page = page(pos, end)
            if candidate_page is None:
                continue
            page_len, page_bytes = candidate_page
            suffix_len, suffix_pages = dp[end]
            candidate = (page_len + suffix_len, (page_bytes,) + suffix_pages)
            if best is None or candidate < best:
                best, best_end = candidate, end
        if best is not None:
            dp[pos] = best
            choice[pos] = best_end

    if 0 not in dp:
        raise ValueError(
            "no feasible page partition for the given split points, "
            "per-page symbol cap and code-length limit"
        )

    total, pages = dp[0]
    segments = []
    pos = 0
    while pos < n:
        end = choice[pos]
        segments.append((pos, end))
        pos = end
    return EncodedStream(list(pages), segments, total)


def decode_page(page: bytes, max_code_len: int = MAX_CODE_LEN_LIMIT) -> list[int]:
    """Decode one page independently, returning its symbol list.

    The header end is found by accumulating run lengths until the 8-entry
    symbol table is covered; data ends at the reserved all-ones control word;
    the remaining bits of the final byte must be zero padding.
    """
    _check_max_code_len(max_code_len)
    data = bytes(page)
    if not data:
        raise ValueError("empty page")

    bits: list[int] = []
    for byte in data:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)

    pos = 0

    def read(nbits: int) -> int:
        nonlocal pos
        if pos + nbits > len(bits):
            raise ValueError("truncated page header")
        value = 0
        for _ in range(nbits):
            value = (value << 1) | bits[pos]
            pos += 1
        return value

    lengths: list[int] = []
    while len(lengths) < NUM_SYMBOLS:
        value = read(RUN_VALUE_BITS)
        run = read(RUN_LENGTH_BITS) + 1
        if len(lengths) + run > NUM_SYMBOLS:
            raise ValueError("header runs exceed the symbol table")
        if value > max_code_len:
            raise ValueError("code length above the configured limit")
        lengths.extend([value] * run)

    codes = canonical_code(lengths, max_code_len)  # validates the Kraft sum
    reverse = {codeword: symbol for symbol, codeword in codes.items()}
    control, control_len = control_word(max_code_len)

    out: list[int] = []
    buffer = 0
    buffer_len = 0
    while True:
        if pos >= len(bits):
            raise ValueError("page ends without the reserved control word")
        buffer = (buffer << 1) | bits[pos]
        pos += 1
        buffer_len += 1
        if buffer_len == control_len and buffer == control:
            break
        symbol = reverse.get((buffer, buffer_len))
        if symbol is not None:
            out.append(symbol)
            buffer = 0
            buffer_len = 0
        elif buffer_len >= max_code_len:
            raise ValueError("undecodable bit pattern in page data")

    if any(bits[pos:]):
        raise ValueError("non-zero padding after the control word")
    return out


def decode_pages(
    pages: Sequence[bytes], max_code_len: int = MAX_CODE_LEN_LIMIT
) -> list[int]:
    """Decode every page independently and concatenate the symbols."""
    out: list[int] = []
    for page in pages:
        out.extend(decode_page(page, max_code_len))
    return out
