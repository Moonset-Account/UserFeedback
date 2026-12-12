#!/usr/local/bin/python3
"""Subtitle glyph-cluster events, implemented from the task convention.

The convention is the one demonstrated by the public reference material
``P23.py`` shipped with the task:

* A glyph cluster begins at an independent base character.
* Combining marks (Unicode general category ``M*``) merge into the preceding
  base: ``a`` + U+0301 -> one cluster ``a\\u0301``.
* U+200D ZERO WIDTH JOINER attaches to the current cluster and the next
  character attaches to that same cluster as well, so ``👩`` + ZWJ + ``🏫``
  is a single cluster.
* ``|`` terminates the current cluster and the record: a ``cluster`` event
  carrying the cluster just ended, then an ``end`` event, both at the byte
  offset just past the bar.
* The next independent base character's bytes being complete makes the
  previous glyph visible as a block: a ``cluster`` event carrying the
  previous cluster is emitted at the byte offset just past that new base
  codepoint.  Its combining marks are *not* needed to trigger the event.

Consequences guaranteed by this implementation:

* The stream may be split at any byte boundary -- inside a UTF-8 sequence,
  between a base and its combining marks, or between a ZWJ and the character
  it joins -- and the event sequence is unchanged.  No event is emitted
  before the bytes it depends on have arrived.
* The wire itself is a byte-for-byte echo; only events are derived.

Public API: :class:`GlyphStream` (incremental), :func:`decode_wire`,
:func:`iter_events`, plus :func:`build_records` which reproduces the public
reference generator.  Events are ``[byte_offset, [name, value]]`` exactly as
in the reference JSON.
"""

from __future__ import annotations

import argparse
import base64
import codecs
import json
import random
import sys
import unicodedata
from functools import lru_cache
from typing import Dict, Iterable, Iterator, List, Optional, Tuple, Union

__all__ = [
    "BAR",
    "ZWJ",
    "GlyphStream",
    "decode_wire",
    "iter_events",
    "build_records",
    "Event",
    "Chunk",
]

BAR = "|"
ZWJ = "‍"

#: The character groups exercised by the public reference material.
CLUSTERS: Tuple[str, ...] = ("á", "b", "ë́", "👩‍🏫", "x", "字")

Event = List[Union[int, list]]
Chunk = Union[bytes, bytearray, memoryview, str]


@lru_cache(maxsize=65536)
def _is_combining(ch: str) -> bool:
    """True for Unicode combining marks (Mn, Mc, Me)."""
    return unicodedata.category(ch)[0] == "M"


def _utf8_len(ch: str) -> int:
    """Length in bytes of a single decoded codepoint."""
    cp = ord(ch)
    if cp < 0x80:
        return 1
    if cp < 0x800:
        return 2
    if cp < 0x10000:
        return 3
    return 4


#: Combining marks live at or above U+0300; anything lower is a base.
_MARKS_START = 0x300

# Character classes used by the state machine.
_BASE = 0
_MARK = 1
_ZWJ = 2
_BAR = 3

_class_cache: Dict[str, Tuple[int, int]] = {}


def _classify(ch: str) -> Tuple[int, int]:
    """Return ``(kind, utf8_length)`` for a decoded codepoint.

    ``kind`` is one of ``_BASE`` (independent base character), ``_MARK``
    (Unicode combining mark, category ``M*``), ``_ZWJ`` or ``_BAR``.
    """
    hit = _class_cache.get(ch)
    if hit is not None:
        return hit
    n = _utf8_len(ch)
    if ch == BAR:
        kind = _BAR
    elif ch == ZWJ:
        kind = _ZWJ
    elif ord(ch) >= _MARKS_START and _is_combining(ch):
        kind = _MARK
    else:
        kind = _BASE
    if len(_class_cache) >= 4096:
        _class_cache.clear()
    _class_cache[ch] = (kind, n)
    return kind, n


def _as_bytes(data: Chunk) -> bytes:
    if isinstance(data, str):
        return data.encode("utf-8")
    if isinstance(data, bytes):
        return data
    return bytes(data)


class GlyphStream:
    """Incremental glyph-cluster event emitter.

    ``feed()`` accepts ``bytes``-like chunks (or ``str``, encoded as UTF-8)
    and returns the events completed by that chunk, without waiting for the
    rest of the stream.  An incomplete UTF-8 sequence at the end of a chunk
    is buffered internally; byte offsets always refer to complete codepoints.

    ``finish()`` flushes the incremental decoder and raises
    :class:`UnicodeDecodeError` if the stream ends mid-sequence.  A cluster
    still open at end of stream is deliberately not emitted: per the
    convention a glyph becomes visible only when the following independent
    base (or the terminating bar) arrives.
    """

    __slots__ = (
        "_decoder",
        "_offset",
        "_cur",
        "_prev",
        "_after_zwj",
        "_events",
        "_wire",
        "_keep_events",
        "_keep_wire",
        "_event_count",
        "_finished",
    )

    def __init__(self, *, keep_events: bool = False, keep_wire: bool = False):
        self._decoder = codecs.getincrementaldecoder("utf-8")("strict")
        self._offset = 0
        self._cur: List[str] = []
        self._prev: Optional[str] = None
        self._after_zwj = False
        self._events: List[Event] = []
        self._wire = bytearray()
        self._keep_events = keep_events
        self._keep_wire = keep_wire
        self._event_count = 0
        self._finished = False

    # -- introspection ---------------------------------------------------
    @property
    def offset(self) -> int:
        """Byte offset just past the last completely decoded codepoint."""
        return self._offset

    @property
    def pending_bytes(self) -> int:
        """Buffered bytes of an as-yet incomplete UTF-8 sequence."""
        return len(self._decoder.getstate()[0])

    @property
    def event_count(self) -> int:
        return self._event_count

    @property
    def events(self) -> List[Event]:
        """All events so far (populated only with ``keep_events=True``)."""
        return self._events

    @property
    def wire(self) -> bytes:
        """All input bytes so far (populated only with ``keep_wire=True``)."""
        return bytes(self._wire)

    @property
    def current_cluster(self) -> str:
        """Text of the cluster currently being accumulated."""
        return "".join(self._cur)

    # -- feeding ---------------------------------------------------------
    def feed(self, data: Chunk) -> List[Event]:
        """Consume one chunk and return the events it completed."""
        if self._finished:
            raise ValueError("feed() called after finish()")
        raw = _as_bytes(data)
        if self._keep_wire:
            self._wire.extend(raw)

        out: List[Event] = []
        for ch in self._decoder.decode(raw):
            self._consume(ch, out)
        self._event_count += len(out)
        if self._keep_events:
            self._events.extend(out)
        return out

    def finish(self) -> None:
        """Mark end of stream, validating UTF-8 completeness."""
        if self._finished:
            return
        tail = self._decoder.decode(b"", final=True)
        # ``final=True`` only yields text for a buffered *complete* sequence;
        # consume any such text through the normal path for consistency.
        if tail:
            out: List[Event] = []
            for ch in tail:
                self._consume(ch, out)
            self._event_count += len(out)
            if self._keep_events:
                self._events.extend(out)
        self._finished = True

    # -- core state machine ---------------------------------------------
    def _consume(self, ch: str, out: List[Event]) -> None:
        kind, n = _classify(ch)
        if kind == _BAR:
            self._offset += n
            if self._cur:
                self._prev = "".join(self._cur)
                self._cur.clear()
            if self._prev is not None:
                out.append([self._offset, ["cluster", self._prev]])
            out.append([self._offset, ["end"]])
            self._prev = None
            self._after_zwj = False
            return

        if self._cur and (self._after_zwj or kind != _BASE):
            # Extend the cluster in progress: a combining mark, the ZWJ
            # itself, or the base character joined by a preceding ZWJ.
            self._cur.append(ch)
            self._offset += n
            self._after_zwj = kind == _ZWJ
            return

        # A new independent base character starts a new cluster.  Its bytes
        # are complete now -- exactly when the previous cluster becomes
        # visible as a block.  A mark with no base before it likewise starts
        # its own cluster (UAX #29: no break before Extend).
        if self._cur:
            self._prev = "".join(self._cur)
            self._cur = [ch]
            self._offset += n
            out.append([self._offset, ["cluster", self._prev]])
        else:
            self._cur = [ch]
            self._offset += n
        self._after_zwj = kind == _ZWJ


def iter_events(chunks: Iterable[Chunk], *, keep_wire: bool = False) -> Iterator[Event]:
    """Yield events while consuming an iterable of byte chunks."""
    stream = GlyphStream(keep_wire=keep_wire)
    for chunk in chunks:
        yield from stream.feed(chunk)
    stream.finish()


def decode_wire(data: Chunk, chunk_size: int = 0) -> List[Event]:
    """Segment a complete wire and return all events.

    ``chunk_size > 0`` replays the wire through the streaming decoder in
    chunks of that size; the result is identical to a single ``feed()``.
    """
    stream = GlyphStream(keep_events=True)
    view = memoryview(_as_bytes(data))
    if chunk_size and chunk_size > 0:
        for start in range(0, len(view), chunk_size):
            stream.feed(view[start:start + chunk_size])
    else:
        stream.feed(view)
    stream.finish()
    return stream.events


def build_records(rng: random.Random, n: int) -> Tuple[bytes, List[Event]]:
    """Reproduce the public reference generator.

    Returns ``(wire, events)`` exactly as the reference material produces
    them: ``n`` records of seven clusters each, every record terminated by
    ``|`` with a ``cluster`` event for the last cluster and an ``end`` event.
    """
    data = bytearray()
    events: List[Event] = []

    def add(text: str, *evs: list) -> None:
        data.extend(text.encode("utf-8"))
        events.extend([len(data), list(e)] for e in evs)

    for _ in range(n):
        words = [rng.choice(CLUSTERS) for _ in range(7)]
        last: Optional[str] = None
        for x in words:
            add(x[0], *([["cluster", last]] if last is not None else []))
            add(x[1:])
            last = x
        add(BAR, ["cluster", last], ["end"])
    return bytes(data), events


def _load_payload(raw: bytes) -> bytes:
    """Accept a P23-style JSON object (wire_base64) or raw wire bytes."""
    if raw.lstrip().startswith(b"{"):
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return raw
        if isinstance(payload, dict) and "wire_base64" in payload:
            return base64.b64decode(payload["wire_base64"])
    return raw


def _cmd_decode(args: argparse.Namespace) -> int:
    if args.input == "-":
        raw = sys.stdin.buffer.read()
    else:
        with open(args.input, "rb") as fh:
            raw = fh.read()
    mode = args.mode
    if mode == "auto":
        mode = "json" if raw.lstrip().startswith(b"{") else "wire"
    wire = _load_payload(raw) if mode == "json" else raw

    stream = GlyphStream()
    if args.stream:
        # Emit events one per line as soon as the bytes they need arrive.
        step = args.chunk if args.chunk and args.chunk > 0 else 4096
        for start in range(0, len(wire), step):
            for off, ev in stream.feed(wire[start:start + step]):
                json.dump([off, ev], sys.stdout, ensure_ascii=False)
                sys.stdout.write("\n")
        stream.finish()
        return 0

    events = decode_wire(wire, chunk_size=args.chunk or 0)
    result = events if args.events_only else {
        "wire_base64": base64.b64encode(wire).decode("ascii"),
        "events": events,
    }
    json.dump(result, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _cmd_gen(args: argparse.Namespace) -> int:
    wire, events = build_records(random.Random(args.seed), args.records)
    json.dump(
        {
            "wire_base64": base64.b64encode(wire).decode("ascii"),
            "events": events,
        },
        sys.stdout,
        ensure_ascii=False,
    )
    sys.stdout.write("\n")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = cli.add_subparsers(dest="command")

    dec = sub.add_parser("decode", help="emit events for a wire stream")
    dec.add_argument("input", nargs="?", default="-",
                     help="input file, or - for stdin (default)")
    dec.add_argument("--mode", choices=("auto", "wire", "json"), default="auto",
                     help="input interpretation (default: auto-detect)")
    dec.add_argument("--chunk", type=int, default=0,
                     help="feed the wire in N-byte chunks (0 = all at once)")
    dec.add_argument("--stream", action="store_true",
                     help="write one event per line as it becomes available")
    dec.add_argument("--events-only", action="store_true",
                     help="print only the event array")
    dec.set_defaults(func=_cmd_decode)

    gen = sub.add_parser("gen", help="reproduce the public reference generator")
    gen.add_argument("records", type=int, nargs="?", default=4)
    gen.add_argument("seed", type=int, nargs="?", default=17)
    gen.set_defaults(func=_cmd_gen)

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or raw_argv[0] not in ("decode", "gen", "-h", "--help"):
        # No subcommand: behave like the reference material (`P23.py N SEED`).
        raw_argv = ["gen", *raw_argv]
    args = cli.parse_args(raw_argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
