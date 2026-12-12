"""Incremental, byte-accurate parser for the P13 subtitle wire format.

The parser is a *block* parser.  A block is a run of complete lines terminated
by an empty line (the blank separator).  A sealed block is a cue exactly when
its first line is a ``cue-<id>`` header and its second line is a time range
containing ``-->``.  Anything else -- in particular the ``00:01 --> 00:03``
line inside the repeated NOTE remark -- is treated as remark text and can
never produce a cue.  Body lines are never re-interpreted as timing even when
they contain arrows such as ``text --> word``.

A cue is returned from ``feed()`` in the very call that consumes its sealing
newline.  There is no look-ahead for the next byte, so pausing the replay at a
blank line leaves the cue already readable.

The parser is safe to start at an arbitrary byte offset (reader handoff):
``start_offset`` tells it the absolute position of the first fed byte, and the
ASCII ``\\n`` delimiter re-synchronises line framing immediately.  A block that
was already open before the handoff is classified from the lines the new reader
actually sees; only genuine ``cue-`` blocks are ever emitted, which guarantees
no phantom hints.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from .model import Cue, ParseStats

# A time token is the P13 dialect (``0:01`` / ``108:03`` / ``00:01``) and the
# usual SRT/VTT forms with hours / fractional seconds.
_TIME_TOKEN = r"\d{1,3}(?::\d{2}){1,2}(?:[.,]\d{1,3})?"
TIMING_RE = re.compile(rf"^\s*{_TIME_TOKEN}\s*-->\s*{_TIME_TOKEN}\s*$")
CUE_HEADER_RE = re.compile(r"^cue-\S+$")
ARROW_RE = re.compile(r"-->")

#: The problem's continuation budget: no resume from an arbitrary byte may
#: need more than this many bytes of working context to re-synchronise.
RESUME_BYTE_BUDGET = 192


def is_cue_header(line: str) -> bool:
    return bool(CUE_HEADER_RE.match(line))


def is_timing_line(line: str) -> bool:
    return bool(TIMING_RE.match(line))


class StreamingCueParser:
    """Feed bytes incrementally and obtain cues at their seal boundaries.

    Parameters
    ----------
    start_offset:
        Absolute stream offset of the first byte passed to :meth:`feed`.
        Use a non-zero value when a new read end takes over at an arbitrary
        position.
    """

    def __init__(self, start_offset: int = 0) -> None:
        if start_offset < 0:
            raise ValueError("start_offset must be non-negative")
        self._pos = int(start_offset)
        # Bytes of the line currently being assembled (excludes its '\n').
        self._line: bytearray = bytearray()
        # Completed, non-empty lines of the block currently open: (text, start).
        self._block: list[tuple[str, int]] = []
        self._block_start: Optional[int] = None
        self._ordinal = 0
        self.cues: list[Cue] = []
        self.seal_offsets: list[int] = []
        self.stats = ParseStats(bytes_consumed=int(start_offset))

    # ------------------------------------------------------------------ state
    @property
    def position(self) -> int:
        """Absolute offset of the next unconsumed byte."""
        return self._pos

    @property
    def retained_bytes(self) -> int:
        """Bytes currently held for line/block reassembly."""
        total = len(self._line)
        for text, _ in self._block:
            total += len(text.encode("utf-8")) + 1  # + newline accounting
        if self._block_start is not None:
            total += 0
        return total

    def release(self) -> None:
        """Drop all reassembly state (used when a connection is handed off)."""
        self._line.clear()
        self._block.clear()
        self._block_start = None

    # ------------------------------------------------------------------ feed
    def feed(self, data: bytes | bytearray | str) -> list[Cue]:
        """Consume ``data`` and return every cue sealed by this call."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("feed expects bytes-like or str")
        data = bytes(data)
        if not data:
            return []

        produced: list[Cue] = []
        base = self._pos
        chunk_start = 0
        length = len(data)

        while True:
            nl = data.find(b"\n", chunk_start)
            if nl == -1:
                self._line.extend(data[chunk_start:])
                self._update_peak()
                break

            # The completed line's bytes live partly in self._line (a prefix
            # from an earlier feed) and partly in this chunk.
            line_bytes = bytes(self._line) + data[chunk_start:nl]
            end_offset = base + nl + 1  # offset just after the '\n'
            line_start = end_offset - 1 - len(line_bytes)

            self._line.clear()
            self.stats.lines_seen += 1
            self._consume_line(line_bytes, line_start, end_offset, produced)
            chunk_start = nl + 1

        self._pos = base + length
        self.stats.bytes_consumed = self._pos
        return produced

    def _update_peak(self) -> None:
        peak = self.retained_bytes
        if peak > self.stats.peak_retained_bytes:
            self.stats.peak_retained_bytes = peak

    def finish(self) -> list[Cue]:
        """Signal end of input.

        A trailing block without its sealing blank line is *not* emitted:
        the contract is "sealed block is readable".  All P13 fixtures end on
        a seal, so this normally returns an empty list.
        """
        return []

    # ------------------------------------------------------------- line/block
    def _consume_line(
        self,
        line_bytes: bytes,
        line_start: int,
        end_offset: int,
        produced: list[Cue],
    ) -> None:
        try:
            text = line_bytes.decode("utf-8")
        except UnicodeDecodeError:
            # The fixture is valid UTF-8; a corrupt/resumed fragment must not
            # crash the reader.  Replace so block classification stays textual.
            text = line_bytes.decode("utf-8", errors="replace")
        if text.endswith("\r"):  # tolerate CRLF without changing offsets
            text = text[:-1]

        if "-->" in text:
            self.stats.arrow_lines += 1
        if is_timing_line(text):
            self.stats.timing_like_lines += 1

        if text == "":
            # Empty line seals the current block.
            self._seal_block(end_offset, produced)
            return

        if self._block_start is None:
            self._block_start = line_start
        self._block.append((text, line_start))
        self._update_peak()

    def _seal_block(self, seal_offset: int, produced: list[Cue]) -> None:
        self.stats.blocks_sealed += 1
        self.seal_offsets.append(seal_offset)

        lines = [text for text, _ in self._block]
        block_start = self._block_start if self._block_start is not None else seal_offset

        is_cue = (
            len(lines) >= 2
            and is_cue_header(lines[0])
            and is_timing_line(lines[1])
        )

        if is_cue:
            cue = Cue(
                ordinal=self._ordinal,
                cue_id=lines[0],
                timing=lines[1],
                body=tuple(lines[2:]),
                start_offset=block_start,
                seal_offset=seal_offset,
            )
            self._ordinal += 1
            self.stats.cue_blocks += 1
            self.cues.append(cue)
            produced.append(cue)
        else:
            # NOTE/remark blocks and any resumed fragment are non-cue input.
            # A timing-looking line inside them is never promoted to a cue.
            if any(is_timing_line(t) for t in lines):
                self.stats.note_blocks += 1
            else:
                self.stats.ignored_blocks += 1

        self._block.clear()
        self._block_start = None

    # ------------------------------------------------------------- convenience
    def parse(self, data: bytes | bytearray | str) -> list[Cue]:
        """Feed a complete blob and return all cues (cumulative list)."""
        self.feed(data)
        self.finish()
        return list(self.cues)


def parse_wire(data: bytes | bytearray | str, start_offset: int = 0) -> list[Cue]:
    """Parse a complete wire blob in one shot."""
    return StreamingCueParser(start_offset=start_offset).parse(data)


def seal_offsets(wire: bytes) -> list[int]:
    """Return every block-seal offset found in ``wire`` (byte-accurate)."""
    return _all_seals(wire)


def _all_seals(wire: bytes) -> list[int]:
    """Scan newline framing and return offsets just after blank-line newlines."""
    seals: list[int] = []
    prev_nl = -1
    pos = 0
    while True:
        nl = wire.find(b"\n", pos)
        if nl == -1:
            break
        # The line terminated by this newline is empty iff the previous newline
        # is immediately before it (or this is the first byte of the stream).
        if nl == prev_nl + 1:
            seals.append(nl + 1)
        prev_nl = nl
        pos = nl + 1
    return seals
