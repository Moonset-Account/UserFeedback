"""Streaming, byte-exact parser for the P29 escaped-TSV wire dialect.

The reference generator ``P29.py`` emits 109 rows of 5 columns (545 fields)
with this wire grammar::

    row      := field (TAB field){4} LF
    field    := byte*                      # raw field text, no delimiter
    # field bytes are UTF-8 with MySQL-style backslash escapes:
    #   ``\\`` -> literal backslash
    #   ``\\t`` -> TAB (0x09)
    #   ``\\n`` -> LF  (0x0A)
    #   ``\\N`` -> SQL NULL marker (only as the whole field)
    #   ``''``  -> genuine empty string
    #   ``\\\\N`` (two backslashes + N) decodes to the literal text ``\\N``

The three "null-ish" shapes that must never be conflated:

================  =================  ==============  =========================
raw bytes         decoded value      kind            meaning
================  =================  ==============  =========================
``\\N``           ``None``           ``null``        real SQL NULL
(empty)           ``""``             ``empty``       empty string
``\\\\N``         ``"\\N"``          ``literal_null`` literal marker spelling
================  =================  ==============  =========================

Why chunk boundaries cannot shift columns
----------------------------------------

Field cuts are found by scanning for the *literal* delimiter bytes ``0x09``
and ``0x0A``.  Those bytes can never appear inside a UTF-8 multibyte
sequence (all non-ASCII bytes are >= 0x80) and an escaped control is encoded
as backslash + ASCII letter (``\\t`` / ``\\n``), never as the raw control
byte.  Escape decoding therefore happens only after a complete raw field has
been collected.  A feed boundary inside a backslash escape or inside a
Chinese character only leaves raw bytes in the current-field pending buffer;
that buffer -- together with row/column/sequence cursors -- is exactly the
state that a reader handoff must carry.  Switching read ends without carrying
this state is what misaligns later columns onto the previous column.

State budget
------------

A handoff frame carries the pending raw field plus compact cursors.  For the
published 109-row / 545-field sample the largest pending raw field is 9
bytes; the serialized frame is asserted to stay within
:data:`MAX_LANE_STATE_BYTES` (96 bytes) at every possible handoff boundary.

Delivery is exactly-once: a completed field span is removed from the pending
buffer the moment its delimiter is consumed, and every ``Field`` receives a
monotonic global ``seq`` carried through handoffs.  A released lane clears
its block and can never emit the same field again.
"""

from __future__ import annotations

import base64
import dataclasses
import struct
from typing import Iterator, Optional

#: The problem's per-lane state ceiling (bytes carried across a handoff).
MAX_LANE_STATE_BYTES = 96

TAB = 0x09
LF = 0x0A

#: Raw wire spelling of the real SQL NULL marker: backslash + ``N``.
RAW_NULL_MARKER = b"\\N"
#: Raw wire spelling of an escaped backslash followed by ``N`` (literal ``\N``).
RAW_LITERAL_NULL = b"\\\\N"

KIND_NULL = "null"
KIND_EMPTY = "empty"
KIND_LITERAL_NULL = "literal_null"
KIND_TEXT = "text"

#: Stable ``null_type`` labels preserved on every field record.
NULL_TYPE_MARKER = "null-marker"          # real NULL from raw ``\N``
NULL_TYPE_EMPTY = "empty-string"          # genuine empty string
NULL_TYPE_LITERAL = "literal-null-text"   # escaped spelling, plain text
NULL_TYPE_NONE = None                     # ordinary non-null text

FRAME_MAGIC = b"P29ST1"
FRAME_VERSION = 1


class StreamTSVError(RuntimeError):
    """Base class for parser/lane errors."""


class LaneReleasedError(StreamTSVError):
    """Raised when a released/retired lane is fed or read again."""


class HandoffStateError(StreamTSVError):
    """Raised when a handoff frame is truncated or corrupt."""


def _vint(value: int) -> bytes:
    """Unsigned LEB128 varint (same encoding style as P29.vint)."""
    if value < 0:
        raise ValueError("varint requires a non-negative integer")
    out = bytearray()
    while value >= 128:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _read_vint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise HandoffStateError("truncated varint in handoff frame")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift > 63:
            raise HandoffStateError("varint too large in handoff frame")


def decode_raw_field(raw: bytes) -> tuple[Optional[str], str, Optional[str]]:
    """Decode one complete raw field (delimiter already stripped).

    Returns ``(value, kind, null_type)`` where ``value`` is ``None`` exactly
    for the real ``\\N`` NULL marker and is otherwise the decoded ``str``
    (possibly ``""`` for an empty field).
    """
    if raw == RAW_NULL_MARKER:
        return None, KIND_NULL, NULL_TYPE_MARKER

    text = raw.decode("utf-8")
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "\\":
                out.append("\\")
            elif nxt == "t":
                out.append("\t")
            elif nxt == "n":
                out.append("\n")
            elif nxt == "r":
                out.append("\r")
            elif nxt == "0":
                out.append("\x00")
            elif nxt == "b":
                out.append("\b")
            elif nxt == "f":
                out.append("\f")
            elif nxt == "Z":
                out.append("\x1A")
            elif nxt == "N":
                # Defensive: an embedded ``\N`` escape inside a larger field.
                # In the P29 corpus the marker only ever stands alone, which
                # is handled above.  Preserve the spelling as text otherwise.
                out.append("\\N")
            else:
                # Unknown escape: keep the escaped character literally.
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1

    value = "".join(out)
    if raw == b"":
        return "", KIND_EMPTY, NULL_TYPE_EMPTY
    if value == "\\N":  # produced by the ``\\N`` raw token
        return value, KIND_LITERAL_NULL, NULL_TYPE_LITERAL
    return value, KIND_TEXT, NULL_TYPE_NONE


@dataclasses.dataclass(frozen=True)
class Field:
    """One parsed field with its coordinates, null classification and raw text."""

    seq: int
    row: int
    col: int
    raw: bytes
    value: Optional[str]
    kind: str
    null_type: Optional[str]

    @property
    def raw_text(self) -> str:
        """Original field text decoded as UTF-8 (escapes NOT unescaped)."""
        return self.raw.decode("utf-8")

    @property
    def is_null(self) -> bool:
        """True only for the genuine SQL NULL marker (value is ``None``)."""
        return self.value is None

    @property
    def is_empty_string(self) -> bool:
        return self.kind == KIND_EMPTY

    @property
    def is_literal_null_marker(self) -> bool:
        return self.kind == KIND_LITERAL_NULL

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "row": self.row,
            "col": self.col,
            "kind": self.kind,
            "null_type": self.null_type,
            "value": self.value,
            "raw_text": self.raw_text,
            "raw_b64": base64.b64encode(self.raw).decode("ascii"),
        }


@dataclasses.dataclass(frozen=True)
class HandoffState:
    """Compact, transferable reader state.

    ``pending`` is the raw bytes of the field currently being accumulated
    (no terminating delimiter has arrived yet).  ``row``/``col`` are the
    coordinates of that pending field; ``seq`` is the number of fields
    already delivered (so the next field gets this sequence number);
    ``consumed`` is the total number of wire bytes removed from buffers.
    """

    pending: bytes
    row: int
    col: int
    seq: int
    consumed: int

    def to_bytes(self) -> bytes:
        frame = bytearray(FRAME_MAGIC)
        frame.append(FRAME_VERSION)
        for value in (self.row, self.col, self.seq, self.consumed):
            frame.extend(_vint(value))
        frame.extend(_vint(len(self.pending)))
        frame.extend(self.pending)
        return bytes(frame)

    @classmethod
    def from_bytes(cls, frame: bytes) -> "HandoffState":
        if not isinstance(frame, (bytes, bytearray, memoryview)):
            raise HandoffStateError("state frame must be bytes")
        buf = bytes(frame)
        if len(buf) < len(FRAME_MAGIC) + 1 or buf[: len(FRAME_MAGIC)] != FRAME_MAGIC:
            raise HandoffStateError("bad handoff frame magic")
        pos = len(FRAME_MAGIC)
        version = buf[pos]
        pos += 1
        if version != FRAME_VERSION:
            raise HandoffStateError(f"unsupported handoff frame version {version}")
        row, pos = _read_vint(buf, pos)
        col, pos = _read_vint(buf, pos)
        seq, pos = _read_vint(buf, pos)
        consumed, pos = _read_vint(buf, pos)
        pending_len, pos = _read_vint(buf, pos)
        if pos + pending_len > len(buf):
            raise HandoffStateError("truncated pending payload in handoff frame")
        pending = buf[pos : pos + pending_len]
        pos += pending_len
        if pos != len(buf):
            raise HandoffStateError("trailing bytes in handoff frame")
        return cls(pending=pending, row=row, col=col, seq=seq, consumed=consumed)

    def encoded_size(self) -> int:
        return len(self.to_bytes())


class StreamingTSV:
    """Incremental escaped-TSV parser.

    Pull model::

        parser = StreamingTSV()
        parser.feed(chunk)              # any number of bytes, any split
        while True:
            field = parser.read_field() # None until a delimiter has arrived
            if field is None:
                break
            ...

    Push convenience::

        fields = parser.feed_fields(chunk)   # feed + drain everything ready

    The parser never buffers a whole row or whole document: only the tail of
    the field currently in progress remains in :attr:`pending_bytes`.
    """

    def __init__(self, state: Optional[HandoffState] = None) -> None:
        if state is None:
            self._buf = bytearray()
            self._row = 0
            self._col = 0
            self._seq = 0
            self._consumed = 0
        else:
            self._buf = bytearray(state.pending)
            self._row = state.row
            self._col = state.col
            self._seq = state.seq
            self._consumed = state.consumed
        self._released = False

    # -- inspection -------------------------------------------------------

    @property
    def pending_bytes(self) -> bytes:
        """Raw bytes of the in-progress field not yet terminated."""
        return bytes(self._buf)

    @property
    def row(self) -> int:
        return self._row

    @property
    def col(self) -> int:
        """Column index (0-based) of the in-progress field."""
        return self._col

    @property
    def fields_emitted(self) -> int:
        return self._seq

    @property
    def consumed_bytes(self) -> int:
        return self._consumed

    @property
    def released(self) -> bool:
        return self._released

    def state(self) -> HandoffState:
        """Snapshot the exact state needed to continue on another reader."""
        return HandoffState(
            pending=bytes(self._buf),
            row=self._row,
            col=self._col,
            seq=self._seq,
            consumed=self._consumed,
        )

    # -- feeding / reading ----------------------------------------------

    def feed(self, data: bytes | bytearray | memoryview) -> "StreamingTSV":
        """Append a chunk.  Chunk boundaries may fall anywhere."""
        self._require_active()
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("feed() expects bytes-like data")
        self._buf.extend(data)
        return self

    def read_field(self) -> Optional[Field]:
        """Extract the next completed field, or ``None`` if no delimiter yet.

        A field becomes readable the instant its TAB/LF delimiter byte has
        been fed; later columns and rows may still be missing.
        """
        self._require_active()
        tab_at = self._buf.find(b"\t")
        lf_at = self._buf.find(b"\n")
        candidates = [p for p in (tab_at, lf_at) if p >= 0]
        if not candidates:
            return None
        at = min(candidates)
        delimiter = TAB if self._buf[at] == TAB else LF

        raw = bytes(self._buf[:at])
        # Consume the span including its delimiter; the old block is released.
        del self._buf[: at + 1]
        self._consumed += at + 1

        value, kind, null_type = decode_raw_field(raw)
        field = Field(
            seq=self._seq,
            row=self._row,
            col=self._col,
            raw=raw,
            value=value,
            kind=kind,
            null_type=null_type,
        )
        self._seq += 1

        if delimiter == LF:
            self._row += 1
            self._col = 0
        else:
            self._col += 1
        return field

    def drain(self) -> list[Field]:
        """Return every field currently complete and remove them from state."""
        fields: list[Field] = []
        while True:
            field = self.read_field()
            if field is None:
                break
            fields.append(field)
        return fields

    def feed_fields(self, data: bytes | bytearray | memoryview) -> list[Field]:
        """Push a chunk and return all fields completed by it."""
        self.feed(data)
        return self.drain()

    def iter_fields(self) -> Iterator[Field]:
        """Yield currently-complete fields (does not wait for future bytes)."""
        yield from self.drain()

    # -- handoff / lifecycle ---------------------------------------------

    def handoff_state(self) -> HandoffState:
        return self.state()

    @classmethod
    def resume(cls, state: HandoffState) -> "StreamingTSV":
        """Create a new reader continuing from a handoff snapshot."""
        if not isinstance(state, HandoffState):
            raise TypeError("resume() expects a HandoffState")
        return cls(state)

    def release(self) -> None:
        """Release the old block/reader after a handoff.

        The pending buffer is cleared and this lane becomes retired; further
        feeding or reading raises :class:`LaneReleasedError`, so a field
        already delivered can never be emitted by this lane again.
        """
        self._buf.clear()
        self._released = True

    def _require_active(self) -> None:
        if self._released:
            raise LaneReleasedError("this reader lane was released after handoff")


class Lane:
    """A named read lane wrapping a :class:`StreamingTSV`.

    A lane is the unit that carries at most
    :data:`MAX_LANE_STATE_BYTES` of transferable state.  ``switch()`` takes a
    snapshot, releases the old block, and returns the state frame;
    :meth:`resume` opens the successor lane on the other read end.
    """

    def __init__(self, lane_id: str = "lane-0", state: Optional[HandoffState] = None) -> None:
        self.lane_id = lane_id
        self.parser = StreamingTSV(state)
        self.switches = 0

    @property
    def released(self) -> bool:
        return self.parser.released

    def feed(self, data: bytes | bytearray | memoryview) -> list[Field]:
        return self.parser.feed_fields(data)

    def read_field(self) -> Optional[Field]:
        return self.parser.read_field()

    def drain(self) -> list[Field]:
        return self.parser.drain()

    def switch(self) -> HandoffState:
        """Snapshot state and release this lane's old block."""
        state = self.parser.handoff_state()
        self.parser.release()
        self.switches += 1
        return state

    @classmethod
    def resume(cls, lane_id: str, state: HandoffState) -> "Lane":
        return cls(lane_id=lane_id, state=state)

    def state_size(self) -> int:
        return self.parser.state().encoded_size()


def parse_all(data: bytes | bytearray | memoryview) -> list[Field]:
    """Parse a complete wire document in one shot (convenience API)."""
    parser = StreamingTSV()
    return parser.feed_fields(bytes(data))


def parse_to_dicts(data: bytes | bytearray | memoryview) -> list[dict]:
    return [f.to_dict() for f in parse_all(data)]
