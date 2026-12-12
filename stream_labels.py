#!/usr/bin/env python3
"""Streaming decoder for the brace-delimited label wire format of ``P19.py``.

Wire grammar
------------

::

    wire  := ( TEXT | label | "!" )*
    label := "{" body "}"
    body  := TEXT | "\\" CHAR | "{" body "}" | "[" body "]" | "(" body ")"

* A label starts at a top-level ``{`` and ends at the ``}`` that brings
  bracket nesting back to zero.  Nested ``{}``, ``[]`` and ``()`` pairs inside
  the body are kept verbatim in the label value.
* ``\\`` inside a label escapes exactly one character: the backslash is
  dropped, the escaped character is kept literally and never changes nesting
  or packet structure.  That makes ``{``, ``}``, ``[``, ``]``, ``(``, ``)``,
  ``\\`` and ``!`` usable as plain label content.
* ``!`` outside a label closes the current packet and emits a ``packet``
  event.  Inside a label it is ordinary content.
* A label is emitted at the byte that completes its outermost ``}`` -- the
  decoder never waits for the packet's closing ``!``.
* Bytes are decoded as UTF-8 incrementally, so *any* split of the byte stream
  (including splits in the middle of a multi-byte character or between a
  backslash and the character it escapes) yields identical events with
  identical byte offsets.

Offsets reported by :class:`Event` are 1-based end positions: the number of
bytes consumed from the stream at the moment the token was recognised.
"""

from __future__ import annotations

import argparse
import codecs
import json
import sys
from dataclasses import dataclass
from typing import List, Optional, Sequence, Union

__all__ = ["Event", "LabelStreamDecoder", "decode"]

BytesLike = Union[bytes, bytearray, memoryview, str]

# ASCII structural bytes.  Every byte of a multi-byte UTF-8 sequence is >= 0x80,
# so scanning the raw bytes for these values can never split a character.
_OPENERS = {0x7B: 0x7D, 0x5B: 0x5D, 0x28: 0x29}  # '{'->'}', '['->']', '('->')'
_CLOSERS = frozenset(_OPENERS.values())
_LBRACE = 0x7B
_BACKSLASH = 0x5C
_BANG = 0x21


@dataclass(frozen=True)
class Event:
    """One decoded wire token.

    ``offset`` is the 1-based position of the token's final byte, i.e. the
    number of bytes consumed when the token became complete.  For a label that
    is the byte finishing its outermost ``}``; for a packet it is the ``!``.
    """

    offset: int
    kind: str  # "label" | "packet"
    value: Optional[str] = None

    def as_list(self) -> list:
        """Reference-compatible ``[offset, [kind, value?]]`` shape."""
        payload = [self.kind] if self.value is None else [self.kind, self.value]
        return [self.offset, payload]

    def as_tuple(self) -> tuple:
        return (self.offset, self.kind, self.value)


class LabelStreamDecoder:
    """Incremental, chunk-agnostic decoder for the P19 wire format.

    Feed arbitrary byte slices with :meth:`feed`; every returned event is
    already complete.  Events are also accumulated on ``self.events``.
    """

    def __init__(self) -> None:
        self.events: List[Event] = []
        self.received_bytes = 0
        self._in_label = False
        self._open_offset: Optional[int] = None
        self._utf8 = codecs.getincrementaldecoder("utf-8")("strict")
        self._reset_label()

    # ------------------------------------------------------------------ state
    def _reset_label(self) -> None:
        self._stack: List[int] = []
        self._seg = bytearray()
        self._text: List[str] = []
        self._esc = False

    def reset(self) -> None:
        """Forget all state, as if a brand new decoder was created."""
        self.events = []
        self.received_bytes = 0
        self._in_label = False
        self._open_offset = None
        self._utf8.reset()
        self._reset_label()

    @property
    def truncated(self) -> bool:
        """True when the input ended in the middle of a label."""
        return self._in_label

    @property
    def pending_label(self) -> Optional[dict]:
        """Diagnostic view of an unfinished label (``None`` if balanced)."""
        if not self._in_label:
            return None
        tail = "".join(self._text) + self._seg.decode("utf-8", "replace")
        return {"start_offset": self._open_offset, "text": tail,
                "open_brackets": max(len(self._stack) - 1, 0), "escaping": self._esc}

    def _flush_segment(self) -> None:
        if self._seg:
            self._text.append(self._utf8.decode(bytes(self._seg)))
            self._seg.clear()

    # ------------------------------------------------------------------- feed
    def feed(self, data: BytesLike) -> List[Event]:
        """Consume ``data`` and return the events completed by it."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        elif isinstance(data, (bytearray, memoryview)):
            data = bytes(data)

        produced: List[Event] = []
        for b in data:
            self.received_bytes += 1
            if self._in_label:
                if self._esc:
                    # The escaped byte is literal content; the backslash is gone.
                    self._seg.append(b)
                    self._esc = False
                elif b == _BACKSLASH:
                    self._esc = True
                elif b in _OPENERS:
                    # A nested bracket pair, including "{" nested inside a label.
                    self._stack.append(_OPENERS[b])
                    self._seg.append(b)
                elif b in _CLOSERS:
                    if self._stack and b == self._stack[-1]:
                        self._flush_segment()
                        self._stack.pop()
                        if self._stack:
                            self._seg.append(b)
                        else:
                            value = "".join(self._text)
                            self._text = []
                            self._in_label = False
                            self._open_offset = None
                            ev = Event(self.received_bytes, "label", value)
                            produced.append(ev)
                            self.events.append(ev)
                    else:
                        # Unpaired closer: plain content, not a boundary.
                        self._seg.append(b)
                else:
                    self._seg.append(b)
            else:
                if b == _LBRACE:
                    self._in_label = True
                    self._open_offset = self.received_bytes
                    self._reset_label()
                    # The label's own opening brace is the outermost level;
                    # pushing its closer lets nested pairs share one stack.
                    self._stack.append(_OPENERS[_LBRACE])
                elif b == _BANG:
                    ev = Event(self.received_bytes, "packet", None)
                    produced.append(ev)
                    self.events.append(ev)
        return produced

    def feed_bytes(self, data: BytesLike) -> List[Event]:
        """Alias of :meth:`feed` kept for readability at call sites."""
        return self.feed(data)

    def finish(self) -> List[Event]:
        """Signal end of input.

        Incomplete (unterminated) labels are not emitted; :attr:`truncated`
        and :attr:`pending_label` then describe the leftover state.
        """
        return []


def decode(data: BytesLike, chunk_size: Optional[int] = None) -> List[Event]:
    """Decode a complete wire buffer, optionally in fixed-size chunks."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    decoder = LabelStreamDecoder()
    out: List[Event] = []
    if chunk_size and chunk_size > 0:
        for start in range(0, len(data), chunk_size):
            out.extend(decoder.feed(data[start:start + chunk_size]))
    else:
        out.extend(decoder.feed(data))
    out.extend(decoder.finish())
    return out


def _main(argv: Sequence[str]) -> int:
    cli = argparse.ArgumentParser(description="Decode a P19 wire stream into events.")
    cli.add_argument("path", nargs="?", default="-", help="wire file, or '-' for stdin")
    cli.add_argument("--chunk", type=int, default=0, help="feed in N-byte chunks")
    cli.add_argument("--pretty", action="store_true", help="indent the JSON output")
    args = cli.parse_args(argv)

    if args.path == "-":
        data = sys.stdin.buffer.read()
    else:
        with open(args.path, "rb") as fh:
            data = fh.read()

    decoder = LabelStreamDecoder()
    events: List[Event] = []
    if args.chunk > 0:
        for start in range(0, len(data), args.chunk):
            events.extend(decoder.feed(data[start:start + args.chunk]))
    else:
        events.extend(decoder.feed(data))
    events.extend(decoder.finish())

    result = {
        "wire_bytes": len(data),
        "events": [ev.as_list() for ev in events],
        "truncated": decoder.truncated,
    }
    if decoder.truncated:
        result["pending_label"] = decoder.pending_label
    print(json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
