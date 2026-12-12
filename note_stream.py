"""Streaming decoder for the P03 remark (备注) wire format.

Wire grammar (UTF-8) produced by ``P03.folded_text``::

    <name>: <mode>\\n        header line, mode is ``|`` (verbatim) or ``>`` (folded)
      <row>\\n               body row, always framed by exactly two leading spaces
    ...
    .\\n                      terminal period line

Body reconstruction (the rule from the task statement)::

    * mode ``|``: every body line break is preserved (rows joined with ``\\n``).
    * mode ``>``: the break between two adjacent *non-empty* rows becomes a
      single space; a break next to an empty row stays ``\\n``.

Visibility / streaming semantics::

    A note becomes visible exactly when the line that closes it has fully
    arrived -- either the next header line (which closes the previous note)
    or the final ``.`` line.  ``NoteStreamDecoder.feed`` returns the notes that
    became visible during that call, so the previous note is available at once
    even if the connection then idles forever.  Feeding the same bytes under
    any chunk segmentation yields identical notes and identical publication
    byte offsets (offsets are counted in UTF-8 bytes, matching ``P03.Pack``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Iterator, List, Optional, Sequence, Union

__all__ = [
    "Note",
    "ProtocolError",
    "NoteStreamDecoder",
    "RemarkStreamDecoder",
    "render_rows",
    "decode_notes",
    "decode_chunks",
    "iter_notes",
    "parse_remarks",
]

#: Header: ``name: mode`` where mode is the folding marker.  The reference
#: writes exactly ``name + ': ' + mode``.
_HEADER_RE = re.compile(r"^(.+): ([|>])$")

_BODY_PREFIX = "  "
_PERIOD_LINE = "."

Chunk = Union[bytes, bytearray, str]


class ProtocolError(ValueError):
    """The input does not conform to the remark-stream grammar."""


@dataclass(frozen=True)
class Note:
    """One decoded remark.

    ``visible_at`` is the absolute UTF-8 byte offset just after the LF that
    completed the line which published this note (the next header's LF or the
    terminal ``.`` line's LF).  This matches the event offsets recorded by
    ``P03.Pack``.
    """

    index: int
    name: str
    mode: str
    text: str
    visible_at: int
    terminator: str  # ``"header"`` | ``"period"`` | ``"eof"``

    def event(self) -> list:
        """Return the ``[kind, name, text]`` payload shape used by P03."""
        return ["note", self.name, self.text]


def render_rows(rows: Sequence[str], mode: str) -> str:
    """Reconstruct a note body from its decoded (prefix-stripped) rows.

    This is the canonical folding rule; it mirrors
    ``P03.folded_text.lines_to_value`` exactly.
    """
    if mode not in ("|", ">"):
        raise ProtocolError(f"unknown folding mode: {mode!r}")
    pieces: List[str] = []
    for i, row in enumerate(rows):
        if i > 0:
            previous = rows[i - 1]
            if mode == ">" and previous != "" and row != "":
                pieces.append(" ")
            else:
                pieces.append("\n")
        pieces.append(row)
    return "".join(pieces)


class NoteStreamDecoder:
    """Incremental, segmentation-independent remark-stream decoder.

    Feed arbitrary byte/str chunks with :meth:`feed`; newly visible
    :class:`Note` objects are returned immediately and appended to
    :attr:`notes`.  Call :meth:`finish` at end of input (only needed for
    lenient handling of a truncated final line; well-formed streams carry the
    terminal ``.\\n`` and are fully published by ``feed``).
    """

    def __init__(self) -> None:
        self._buffer = bytearray()       # unprocessed suffix (partial line + ...)
        self._total_bytes = 0            # total bytes received so far
        self._phase = "start"            # start -> body -> done
        self._name: Optional[str] = None
        self._mode: Optional[str] = None
        self._rows: List[str] = []
        self.notes: List[Note] = []      # every note published, in order

    # ------------------------------------------------------------------ API
    def reset(self) -> None:
        self._buffer.clear()
        self._total_bytes = 0
        self._phase = "start"
        self._name = None
        self._mode = None
        self._rows = []
        self.notes = []

    @property
    def visible_notes(self) -> tuple[Note, ...]:
        """All notes published so far (the list is append-only)."""
        return tuple(self.notes)

    def feed(self, chunk: Chunk) -> List[Note]:
        """Accept one arbitrary chunk and return notes that became visible."""
        if isinstance(chunk, str):
            raw = chunk.encode("utf-8")
        elif isinstance(chunk, bytearray):
            raw = bytes(chunk)
        elif isinstance(chunk, bytes):
            raw = chunk
        else:
            raise TypeError(f"chunk must be bytes, bytearray or str, got {type(chunk)!r}")

        self._total_bytes += len(raw)
        self._buffer.extend(raw)

        newly: List[Note] = []
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break  # keep the incomplete line buffered
            line_bytes = bytes(self._buffer[:newline])
            del self._buffer[: newline + 1]
            # Absolute offset just after the consumed LF: the buffer now holds
            # exactly the unprocessed suffix of the whole received stream.
            line_end_offset = self._total_bytes - len(self._buffer)
            note = self._handle_line(line_bytes, line_end_offset)
            if note is not None:
                newly.append(note)
        return newly

    def finish(self) -> List[Note]:
        """Flush end-of-input state.

        For a grammatically complete stream this returns ``[]`` (the terminal
        period already published the last note).  A trailing line without LF
        is parsed leniently, and an otherwise-open note is published with
        ``terminator="eof"`` so one-shot callers still get its text.
        """
        newly: List[Note] = []
        if self._buffer:
            trailing = bytes(self._buffer)
            self._buffer.clear()
            note = self._handle_line(trailing, self._total_bytes, eof=True)
            if note is not None:
                newly.append(note)
        if self._phase == "body" and self._name is not None:
            newly.append(self._publish(self._total_bytes, "eof"))
        return newly

    # ------------------------------------------------------------- internals
    def _handle_line(
        self, line_bytes: bytes, end_offset: int, *, eof: bool = False
    ) -> Optional[Note]:
        try:
            line = line_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError(
                f"invalid UTF-8 near byte offset {end_offset}: {exc}"
            ) from exc
        if line.endswith("\r"):  # tolerate CRLF line endings
            line = line[:-1]

        if self._phase == "done":
            raise ProtocolError("unexpected line after terminal '.' line")

        if self._phase == "start":
            if line == _PERIOD_LINE:
                self._phase = "done"  # empty stream: just ".\n"
                return None
            self._begin_header(line)
            return None

        # phase == "body": framing order matters.  Every body line carries the
        # two-space prefix, so a row whose *content* looks like a header is
        # still a body line.
        if line.startswith(_BODY_PREFIX):
            self._rows.append(line[2:])
            return None
        if line == _PERIOD_LINE:
            note = self._publish(end_offset, "period")
            self._phase = "done"
            return note
        match = _HEADER_RE.fullmatch(line)
        if match is not None:
            note = self._publish(end_offset, "header")
            self._begin_header(match.group(0))
            return note
        raise ProtocolError(
            "expected a two-space-indented body line, a next header "
            f"'name: |'/'name: >', or '.'; got {line!r}"
        )

    def _begin_header(self, line: str) -> None:
        match = _HEADER_RE.fullmatch(line)
        if match is None:
            raise ProtocolError(
                f"malformed header line {line!r}; expected 'name: |' or 'name: >'"
            )
        self._name = match.group(1)
        self._mode = match.group(2)
        self._rows = []
        self._phase = "body"

    def _publish(self, visible_at: int, terminator: str) -> Note:
        if self._name is None or self._mode is None:
            raise ProtocolError("cannot publish a note without a header")
        note = Note(
            index=len(self.notes),
            name=self._name,
            mode=self._mode,
            text=render_rows(self._rows, self._mode),
            visible_at=visible_at,
            terminator=terminator,
        )
        self.notes.append(note)
        return note


# --------------------------------------------------------------------- API
def decode_notes(data: Chunk) -> List[Note]:
    """Decode a complete wire (bytes or str) and return all notes in order."""
    decoder = NoteStreamDecoder()
    decoder.feed(data)
    decoder.finish()
    return list(decoder.notes)


def decode_chunks(chunks: Iterable[Chunk]) -> List[Note]:
    """Feed an iterable of arbitrary chunks and return all decoded notes."""
    decoder = NoteStreamDecoder()
    for chunk in chunks:
        decoder.feed(chunk)
    decoder.finish()
    return list(decoder.notes)


def iter_notes(data: Chunk) -> Iterator[Note]:
    """Yield notes as they become visible while decoding ``data``."""
    decoder = NoteStreamDecoder()
    for note in decoder.feed(data):
        yield note
    for note in decoder.finish():
        yield note


# A descriptive alias for callers that prefer the domain vocabulary.
RemarkStreamDecoder = NoteStreamDecoder
parse_remarks = decode_notes
