"""Incremental parser for the P21 index stream (索引流).

Wire grammar (the one stated in the task and produced by the published
reference material ``P21.py``)::

    field := type_byte u16_le_length payload
    type_byte := b'K' (0x4B) | b'M' (0x4D)
    u16_le_length := unsigned 16-bit little-endian byte count of ``payload``

* ``K`` fields carry a *name*; names must be returned in stream order.
* ``M`` fields carry opaque *metadata* and must be skipped.  Their payload is
  arbitrary bytes and may contain byte sequences that look exactly like a
  ``K`` header (``b'K'`` + a little-endian length), so a scanner that looks
  for ``K`` bytes is unsafe.  Framing is therefore driven solely by the
  length prefix of the field currently being parsed.

Streaming semantics
-------------------
:class:`IndexStreamParser` is a stateful, segmentation-independent decoder.
:meth:`IndexStreamParser.feed` accepts arbitrary ``bytes``/``bytearray``/
``str`` chunks and returns the :class:`Key` records whose complete ``K``
frame arrived inside that call -- results are published as soon as the final
payload byte of a ``K`` field is present, never waiting for end of stream.
A frame split across any number of chunks (including its 3-byte header) is
buffered until complete; a prefix truncated in the middle of an ``M`` field
produces no event and leaves the parser able to accept the continuation.

Offsets are absolute byte offsets in the logical stream and use the same
convention as ``P21.Pack.events``: ``Key.end_offset`` is the offset just after
the last byte of the complete ``K`` frame (i.e. ``len(data)`` right after
``Pack.add`` appended the field).  ``Key.event()`` reproduces the reference
payload shape ``["key", name]`` and :meth:`IndexStreamParser.pack_events`
reproduces the full ``[offset, ["key", name]]`` list emitted by ``P21``.

Only the Python standard library is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator, List, Sequence, Union

__all__ = [
    "K_TYPE",
    "M_TYPE",
    "HEADER_SIZE",
    "Chunk",
    "ProtocolError",
    "Key",
    "IndexStreamParser",
    "IndexStreamDecoder",
    "parse_index_stream",
    "parse_keys",
    "parse_pack_events",
    "decode_chunks",
    "iter_keys",
    "frame",
]

#: Field type markers (single ASCII bytes).
K_TYPE: int = ord("K")
M_TYPE: int = ord("M")

#: One type byte followed by a little-endian u16 length.
HEADER_SIZE: int = 3

Chunk = Union[bytes, bytearray, str]


class ProtocolError(ValueError):
    """The byte stream violates the index-stream framing protocol."""


@dataclass(frozen=True)
class Key:
    """One fully decoded ``K`` (name) field.

    Attributes
    ----------
    index:
        Zero-based ordinal of this ``K`` field among all ``K`` fields seen.
    name:
        The payload decoded as UTF-8 text (the names used by P21 are ASCII
        decimal strings; UTF-8 keeps the format general).
    name_bytes:
        The raw payload bytes, preserved for callers that need exact bytes.
    header_offset:
        Absolute offset of the field's type byte.
    payload_offset:
        Absolute offset of the first payload byte (= ``header_offset + 3``).
    end_offset:
        Absolute offset just after the final payload byte; this equals the
        event offset recorded by ``P21.Pack``.
    """

    index: int
    name: str
    name_bytes: bytes
    header_offset: int
    payload_offset: int
    end_offset: int

    @property
    def type(self) -> str:
        """The field type marker as a one-character string (``"K"``)."""
        return "K"

    def event(self) -> List[str]:
        """Return the P21 event payload shape ``["key", name]``."""
        return ["key", self.name]

    def pack_event(self) -> List[object]:
        """Return the P21 ``Pack.events`` row ``[end_offset, ["key", name]]``."""
        return [self.end_offset, self.event()]


def frame(type_marker: Union[int, bytes, str], payload: Union[bytes, str]) -> bytes:
    """Build one wire field from a type marker and payload.

    Convenience helper for tests and for constructing streams.  The length is
    encoded as unsigned little-endian 16-bit; payloads longer than 65535
    bytes raise :class:`ValueError`, matching the wire width.
    """
    if isinstance(type_marker, str):
        type_byte = ord(type_marker)
    elif isinstance(type_marker, bytes):
        if len(type_marker) != 1:
            raise ValueError("type marker must be exactly one byte")
        type_byte = type_marker[0]
    else:
        type_byte = int(type_marker)
    if not 0 <= type_byte <= 0xFF:
        raise ValueError("type marker must be a byte")
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    length = len(payload)
    if length > 0xFFFF:
        raise ValueError(f"payload too long for u16 length: {length} > 65535")
    return bytes((type_byte,)) + length.to_bytes(2, "little") + payload


def _coerce_bytes(chunk: Chunk) -> bytes:
    if isinstance(chunk, str):
        return chunk.encode("utf-8")
    if isinstance(chunk, bytearray):
        return bytes(chunk)
    if isinstance(chunk, bytes):
        return chunk
    raise TypeError(
        f"chunk must be bytes, bytearray or str, got {type(chunk).__name__!r}"
    )


def _decode_name(payload: bytes, end_offset: int) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError(
            f"K field ending at byte offset {end_offset} has non-UTF-8 name: {exc}"
        ) from exc


class IndexStreamParser:
    """Stateful incremental decoder for the K/M index stream.

    The parser keeps exactly one unconsumed byte buffer plus the partially
    read header/payload state of the field currently in progress.  It never
    scans inside a field payload, so embedded ``K``-like header bytes in an
    ``M`` payload are invisible to framing.

    Typical use::

        parser = IndexStreamParser()
        for block in read_blocks():
            for key in parser.feed(block):
                handle(key)          # published as soon as its K frame closes
        parser.finish()              # no-op for complete, well-formed streams
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        #: Absolute offset of ``self._buffer[0]`` in the logical stream.
        self._buffer_start = 0
        #: State of the field whose header was consumed but whose payload is
        #: still being accumulated: ``(type_byte, payload_length, header_offset)``.
        self._pending: tuple[int, int, int] | None = None
        self._keys: List[Key] = []

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        """Discard all buffered bytes and decoded keys (reuse the parser)."""
        self._buffer.clear()
        self._buffer_start = 0
        self._pending = None
        self._keys.clear()

    @property
    def keys(self) -> List[Key]:
        """All decoded ``K`` records in order (append-only)."""
        return list(self._keys)

    @property
    def names(self) -> List[str]:
        """All decoded K names in order."""
        return [key.name for key in self._keys]

    @property
    def buffered_bytes(self) -> int:
        """Number of received but not yet frame-consumed bytes."""
        return len(self._buffer)

    @property
    def pending_field(self) -> tuple[int, int, int] | None:
        """The partially received field ``(type_byte, length, header_offset)``."""
        return self._pending

    def pack_events(self) -> List[List[object]]:
        """Return ``[[end_offset, ["key", name]], ...]`` in P21 event shape."""
        return [key.pack_event() for key in self._keys]

    # ------------------------------------------------------------------ input
    def feed(self, chunk: Chunk) -> List[Key]:
        """Feed one arbitrary chunk and return K records completed by it.

        The returned list contains exactly the :class:`Key` objects whose
        frame became complete while processing this call; they are also
        appended to :attr:`keys`.  Feeding empty chunks is legal and returns
        an empty list (it models an idle connection).
        """
        raw = _coerce_bytes(chunk)
        self._buffer.extend(raw)

        newly: List[Key] = []
        while True:
            if self._pending is None:
                # Need the full 3-byte header before we know the frame length.
                if len(self._buffer) < HEADER_SIZE:
                    break
                type_byte = self._buffer[0]
                length = int.from_bytes(self._buffer[1:HEADER_SIZE], "little")
                header_offset = self._buffer_start
                # Consume the header; _buffer_start now points at the payload.
                del self._buffer[:HEADER_SIZE]
                self._buffer_start += HEADER_SIZE
                self._pending = (type_byte, length, header_offset)

            type_byte, length, header_offset = self._pending
            if len(self._buffer) < length:
                # Truncated frame: keep accumulating; no event is possible yet.
                break

            payload = bytes(self._buffer[:length])
            del self._buffer[:length]
            self._buffer_start += length
            end_offset = self._buffer_start
            self._pending = None

            if type_byte == K_TYPE:
                key = Key(
                    index=len(self._keys),
                    name=_decode_name(payload, end_offset),
                    name_bytes=payload,
                    header_offset=header_offset,
                    payload_offset=header_offset + HEADER_SIZE,
                    end_offset=end_offset,
                )
                self._keys.append(key)
                newly.append(key)
            elif type_byte == M_TYPE:
                # Metadata is opaque and deliberately discarded; its payload
                # was already skipped by consuming exactly ``length`` bytes.
                continue
            else:
                raise ProtocolError(
                    f"unknown field type byte 0x{type_byte:02X} "
                    f"({chr(type_byte)!r}) at offset {header_offset}; "
                    "expected 'K' (0x4B) or 'M' (0x4D)"
                )
        return newly

    def finish(self, *, strict: bool = False) -> List[Key]:
        """End the current session.

        For a complete, well-formed stream this returns ``[]``: every K has
        already been published by :meth:`feed` as soon as its frame closed.

        With ``strict=False`` (default) a trailing partial header/payload is
        retained silently and no partial K is fabricated -- this is the
        truncation-tolerant behavior required for prefixes of a longer
        session.  With ``strict=True`` a non-empty remainder or an open field
        raises :class:`ProtocolError`.
        """
        if strict and (self._buffer or self._pending is not None):
            if self._pending is not None:
                type_byte, length, header_offset = self._pending
                raise ProtocolError(
                    f"truncated field of type {chr(type_byte)!r} at offset "
                    f"{header_offset}: declared length {length}, "
                    f"{len(self._buffer)} payload byte(s) available at EOF"
                )
            raise ProtocolError(
                f"truncated {len(self._buffer)}-byte field header at EOF "
                f"(stream ends at offset {self._buffer_start + len(self._buffer)})"
            )
        return []


# Descriptive alias for callers that prefer the decoder vocabulary.
IndexStreamDecoder = IndexStreamParser


# ---------------------------------------------------------------------------
# One-shot / functional API
# ---------------------------------------------------------------------------
def parse_index_stream(data: Chunk) -> List[Key]:
    """Decode a complete wire in one call; return all K records in order."""
    parser = IndexStreamParser()
    parser.feed(data)
    parser.finish(strict=True)
    return parser.keys


def parse_keys(data: Chunk) -> List[str]:
    """Return just the ordered K names from a complete wire."""
    return [key.name for key in parse_index_stream(data)]


def parse_pack_events(data: Chunk) -> List[List[object]]:
    """Return the P21 ``events`` shape ``[offset, ["key", name]]`` for a wire."""
    parser = IndexStreamParser()
    parser.feed(data)
    parser.finish(strict=True)
    return parser.pack_events()


def decode_chunks(chunks: Iterable[Chunk]) -> List[Key]:
    """Feed an iterable of arbitrary chunks through one parser.

    Returns all decoded K records.  Segmentation has no effect on the result.
    """
    parser = IndexStreamParser()
    for chunk in chunks:
        parser.feed(chunk)
    parser.finish(strict=True)
    return parser.keys


def iter_keys(data: Chunk) -> Iterator[Key]:
    """Yield K records in order while decoding a complete wire."""
    parser = IndexStreamParser()
    yield from parser.feed(data)
    # A complete wire publishes everything inside feed(); finish is only a
    # strict completeness check.
    parser.finish(strict=True)


def main(argv: Sequence[str] | None = None) -> int:
    """Small CLI: ``index_stream.py [--base64] WIRE_PATH`` -> JSON report.

    Reads a raw wire file (or base64 text with ``--base64``) and prints
    ``{"keys": [...], "events": [[offset, ["key", name]], ...]}``.
    """
    import argparse
    import base64
    import json
    import sys

    cli = argparse.ArgumentParser(description="Decode a P21 K/M index stream.")
    cli.add_argument("path", help="path to a raw wire file (or base64 text with --base64)")
    cli.add_argument("--base64", action="store_true", help="input file contains base64 bytes")
    args = cli.parse_args(argv)

    raw = open(args.path, "rb").read()
    if args.base64:
        raw = base64.b64decode(b"".join(raw.split()))
    try:
        events = parse_pack_events(raw)
    except ProtocolError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(
        json.dumps(
            {"ok": True, "keys": [row[1][1] for row in events], "events": events},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
