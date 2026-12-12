"""Streaming, resumable decoder for the P15 timezone-replay wire format.

The published reference material ``P15.py`` defines the wire grammar and the
canonical expected results::

    ZONE <local_day:int> <utc_offset_minutes:int> LF
    AT   <minute_of_local_day:int> <sample_id:token> LF

Every complete ``AT`` line yields exactly one result in the reference shape::

    ["utc-minute", <absolute_utc_minute>, <sample_id>]

The absolute UTC minute is

    (zone_day + midnight_crossings) * 1440 + minute_of_day - utc_offset

where the local day advances exactly once per midnight crossing.  A crossing
is detected as a backward step of the minute-of-day sequence
(``1439 -> 0``).  In particular, several ``AT 0`` lines carrying the same
minute (sibling annotations at midnight) advance the day only once, so they
all receive the same standard timestamp instead of being dragged into the
next day.

Operational guarantees implemented here:

* Chunk driven: ``feed(chunk)`` processes every line terminated inside the
  chunk and returns its results in that same call -- a complete annotation
  line is visible no later than the current block returns.  A trailing
  fragment without LF is retained internally.
* Exactly-once emission: a line is processed when its terminating LF is
  consumed; results are returned once and never replayed by the decoder.
* Migration safe: ``checkpoint()`` serializes the compact parser state
  (scalars plus the un-terminated trailing fragment and an emitted
  watermark) into a small binary blob.  For the published 109-segment /
  545-result replay every checkpoint is far below the 128 byte recovery
  budget per route.  ``ReplayDecoder.restore(blob)`` continues a migrated
  route from that state without re-emitting already sent results.
* ``ChannelBank`` manages one independent decoder per route ("路"), each
  with its own checkpoint budget.

The module uses only the Python standard library.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Union

__all__ = [
    "MAGIC",
    "VERSION",
    "RECOVERY_LIMIT",
    "ReplayError",
    "ReplayDecoder",
    "ChannelBank",
    "replay_wire",
    "varint_encode",
]

MAGIC = b"P15R"
VERSION = 1
#: Hard recovery-data budget per route stated by the problem.
RECOVERY_LIMIT = 128

BytesLike = Union[bytes, bytearray, str]


class ReplayError(ValueError):
    """Raised when the wire or a recovery blob is malformed."""


# ---------------------------------------------------------------------------
# Compact integer codec (unsigned LEB128, same framing as P15.vint) and
# zig-zag encoding for signed scalar state.
# ---------------------------------------------------------------------------

def varint_encode(value: int) -> bytes:
    """Encode a non-negative integer as unsigned LEB128 (cf. P15.vint)."""
    if value < 0:
        raise ReplayError("varint cannot encode a negative value")
    out = bytearray()
    while value >= 128:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _zigzag_encode(value: int) -> int:
    if value >= 0:
        return value << 1
    return ((-value) << 1) - 1


def _zigzag_decode(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


class _BlobReader:
    def __init__(self, blob: bytes):
        self._blob = blob
        self.pos = 0

    def varint(self) -> int:
        result = 0
        shift = 0
        while True:
            if self.pos >= len(self._blob):
                raise ReplayError("truncated recovery blob (varint)")
            byte = self._blob[self.pos]
            self.pos += 1
            result |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                return result
            shift += 7
            if shift > 63:
                raise ReplayError("varint exceeds 64 bits")

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self._blob):
            raise ReplayError("truncated recovery blob (bytes)")
        chunk = self._blob[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def exhausted(self) -> bool:
        return self.pos == len(self._blob)


# ---------------------------------------------------------------------------
# Streaming decoder
# ---------------------------------------------------------------------------

class ReplayDecoder:
    """Stateful chunk decoder for one timezone-replay route."""

    def __init__(self, checkpoint: Optional[bytes] = None):
        # Bytes fed but not yet split into a complete LF-terminated line.
        self._pending = bytearray()
        # Parser scalar state.
        self._zone_day: Optional[int] = None   # day declared by the current ZONE
        self._day: Optional[int] = None       # current local day after crossings
        self._offset: int = 0                # ZONE UTC offset in minutes
        self._prev_z: Optional[int] = None  # previous AT minute-of-day
        # Observability / watermarks.
        self._segments = 0                   # ZONE lines seen
        self._emitted = 0                    # AT results emitted
        self._fed_bytes = 0                  # total input bytes accepted
        self._consumed_bytes = 0             # bytes of complete lines consumed
        #: End offset (exclusive, in the whole wire) of every emitted line,
        #: aligned one-to-one with the events returned by ``feed`` calls on
        #: this instance (post-restore instances only track their own emits).
        self.event_offsets: List[int] = []
        if checkpoint is not None:
            self._load_checkpoint(checkpoint)

    # -- public streaming API ------------------------------------------------

    def feed(self, chunk: BytesLike) -> List[List]:
        """Accept one block and return all results completed by this block.

        Results are plain ``["utc-minute", minute, sample]`` lists, exactly
        like the inner event tuples produced by ``P15.clock_epochs``.
        """
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        if not isinstance(chunk, (bytes, bytearray)):
            raise TypeError("feed() expects bytes, bytearray or str")

        self._pending.extend(chunk)
        self._fed_bytes += len(chunk)
        # Stream offset corresponding to pending[0] for this call; the buffer
        # is compacted at most once, after all complete lines are extracted.
        base_offset = self._consumed_bytes
        cursor = 0
        consumed_index = 0
        produced: List[List] = []

        while True:
            newline = self._pending.find(b"\n", cursor)
            if newline < 0:
                break  # trailing fragment waits for the next block
            line = bytes(self._pending[cursor:newline])
            end_offset = base_offset + newline + 1
            event = self._process_line(line, end_offset)
            if event is not None:
                produced.append(event)
            cursor = newline + 1
            consumed_index = cursor

        if consumed_index:
            del self._pending[:consumed_index]
            self._consumed_bytes = base_offset + consumed_index
        return produced

    # -- properties ----------------------------------------------------------

    @property
    def segments(self) -> int:
        """Number of ZONE segments encountered."""
        return self._segments

    @property
    def emitted(self) -> int:
        """Number of utc-minute results emitted by this instance."""
        return self._emitted

    @property
    def fed_bytes(self) -> int:
        return self._fed_bytes

    @property
    def consumed_bytes(self) -> int:
        return self._consumed_bytes

    @property
    def pending_bytes(self) -> bytes:
        """The un-terminated trailing fragment currently retained."""
        return bytes(self._pending)

    @property
    def current_day(self) -> Optional[int]:
        return self._day

    @property
    def zone_day(self) -> Optional[int]:
        return self._zone_day

    @property
    def offset_minutes(self) -> int:
        return self._offset

    @property
    def previous_minute(self) -> Optional[int]:
        return self._prev_z

    # -- line handling -------------------------------------------------------

    def _process_line(self, raw_line: bytes, end_offset: int) -> Optional[List]:
        line = raw_line
        if line.endswith(b"\r"):  # tolerate CRLF feeds
            line = line[:-1]
        if not line.strip():
            return None  # blank lines carry no annotation

        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ReplayError(
                f"line at wire offset {end_offset} is not valid UTF-8"
            ) from exc

        fields = text.split(maxsplit=2)
        kind = fields[0] if fields else ""

        if kind == "ZONE":
            if len(fields) != 3:
                raise ReplayError(
                    f"malformed ZONE line at offset {end_offset}: {raw_line!r}"
                )
            try:
                zone_day = int(fields[1])
                offset = int(fields[2])
            except ValueError as exc:
                raise ReplayError(
                    f"non-integer ZONE fields at offset {end_offset}: {raw_line!r}"
                ) from exc
            # A new segment resets midnight-crossing tracking.
            self._zone_day = zone_day
            self._day = zone_day
            self._offset = offset
            self._prev_z = None
            self._segments += 1
            return None

        if kind == "AT":
            if len(fields) != 3 or not fields[2]:
                raise ReplayError(
                    f"malformed AT line at offset {end_offset}: {raw_line!r}"
                )
            try:
                minute_of_day = int(fields[1])
            except ValueError as exc:
                raise ReplayError(
                    f"non-integer AT minute at offset {end_offset}: {raw_line!r}"
                ) from exc
            sample_id = fields[2]

            if self._day is None:
                raise ReplayError(
                    f"AT line at offset {end_offset} precedes any ZONE line"
                )

            # Edge-triggered midnight crossing: the minute-of-day sequence
            # moves backwards.  A repeated equal minute (sibling annotations
            # at 00:00) does not cross again.
            if self._prev_z is not None and minute_of_day < self._prev_z:
                self._day += 1

            utc_minute = self._day * 1440 + minute_of_day - self._offset
            self._prev_z = minute_of_day
            self._emitted += 1
            self.event_offsets.append(end_offset)
            return ["utc-minute", utc_minute, sample_id]

        raise ReplayError(
            f"unknown record kind {kind!r} at offset {end_offset}: {raw_line!r}"
        )

    # -- migration / recovery ------------------------------------------------

    def checkpoint(self) -> bytes:
        """Serialize recovery state (typically a few dozen bytes).

        Layout (all integers use the unsigned LEB128 framing of P15.vint;
        signed scalars are zig-zag encoded)::

            magic "P15R" | version u8 | flags u8
            zigzag(zone_day) | zigzag(day) | zigzag(offset) | zigzag(prev_z or -1)
            vint(segments) | vint(emitted) | vint(fed) | vint(consumed)
            vint(pending_len) | pending bytes

        The state is sufficient for a fresh route instance to continue
        decoding exactly as the migrated instance would; already emitted
        results are represented by the ``emitted`` watermark and are never
        replayed (only bytes after the consumed cursor are processed).
        """
        blob = bytearray(MAGIC)
        blob.append(VERSION)
        blob.append(0x01 if self._day is not None else 0x00)
        blob += varint_encode(_zigzag_encode(
            self._zone_day if self._zone_day is not None else 0))
        blob += varint_encode(_zigzag_encode(
            self._day if self._day is not None else 0))
        blob += varint_encode(_zigzag_encode(self._offset))
        blob += varint_encode(_zigzag_encode(
            self._prev_z if self._prev_z is not None else -1))
        blob += varint_encode(self._segments)
        blob += varint_encode(self._emitted)
        blob += varint_encode(self._fed_bytes)
        blob += varint_encode(self._consumed_bytes)
        blob += varint_encode(len(self._pending))
        blob += self._pending
        return bytes(blob)

    @classmethod
    def restore(cls, checkpoint: bytes) -> "ReplayDecoder":
        """Build a fresh decoder from a ``checkpoint`` blob."""
        decoder = cls()
        decoder._load_checkpoint(checkpoint)
        return decoder

    def _load_checkpoint(self, blob: bytes) -> None:
        if not isinstance(blob, (bytes, bytearray)):
            raise ReplayError("checkpoint must be bytes")
        blob = bytes(blob)
        if len(blob) < len(MAGIC) + 2 or blob[:len(MAGIC)] != MAGIC:
            raise ReplayError("bad recovery blob magic")
        reader = _BlobReader(blob[len(MAGIC):])
        version = reader.take(1)[0]
        if version != VERSION:
            raise ReplayError(f"unsupported checkpoint version {version}")
        flags = reader.take(1)[0]

        zone_day = _zigzag_decode(reader.varint())
        day = _zigzag_decode(reader.varint())
        offset = _zigzag_decode(reader.varint())
        prev_z = _zigzag_decode(reader.varint())
        segments = reader.varint()
        emitted = reader.varint()
        fed = reader.varint()
        consumed = reader.varint()
        pending_len = reader.varint()
        pending = reader.take(pending_len)
        if not reader.exhausted():
            raise ReplayError("trailing bytes after recovery state")

        if flags & 0x01:
            self._zone_day = zone_day
            self._day = day
        else:
            self._zone_day = None
            self._day = None
        self._offset = offset
        self._prev_z = prev_z if prev_z != -1 else None
        self._segments = segments
        self._emitted = emitted
        self._fed_bytes = fed
        self._consumed_bytes = consumed
        self._pending = bytearray(pending)
        # event_offsets belongs to the emitting instance; the restored route
        # starts with an empty list and only records its own future emits.
        self.event_offsets = []

    def checkpoint_size(self) -> int:
        return len(self.checkpoint())


# ---------------------------------------------------------------------------
# Multi-route management ("每路仅有 128 字节恢复数据")
# ---------------------------------------------------------------------------

class ChannelBank:
    """Independent replay decoders keyed by route/channel name."""

    def __init__(self, recovery_limit: int = RECOVERY_LIMIT):
        self._channels: Dict[str, ReplayDecoder] = {}
        self.recovery_limit = recovery_limit

    def channel(self, name: str) -> ReplayDecoder:
        if name not in self._channels:
            self._channels[name] = ReplayDecoder()
        return self._channels[name]

    def feed(self, name: str, chunk: BytesLike) -> List[List]:
        return self.channel(name).feed(chunk)

    def checkpoint(self, name: str) -> bytes:
        return self.channel(name).checkpoint()

    def checkpoint_sizes(self) -> Dict[str, int]:
        return {name: dec.checkpoint_size() for name, dec in self._channels.items()}

    def max_checkpoint_size(self) -> int:
        sizes = self.checkpoint_sizes()
        return max(sizes.values(), default=0)

    def restore(self, name: str, checkpoint: bytes) -> ReplayDecoder:
        decoder = ReplayDecoder.restore(checkpoint)
        self._channels[name] = decoder
        return decoder

    def assert_within_budget(self) -> None:
        over = {
            name: size
            for name, size in self.checkpoint_sizes().items()
            if size > self.recovery_limit
        }
        if over:
            raise ReplayError(
                f"recovery data exceeds {self.recovery_limit} bytes: {over}"
            )


# ---------------------------------------------------------------------------
# Convenience driver
# ---------------------------------------------------------------------------

def replay_wire(
    wire: BytesLike,
    chunks: Optional[Iterable[BytesLike]] = None,
    decoder: Optional[ReplayDecoder] = None,
) -> List[List]:
    """Decode a whole wire or an iterable of chunks; return all events."""
    dec = decoder if decoder is not None else ReplayDecoder()
    if chunks is None:
        return dec.feed(wire)  # type: ignore[arg-type]
    results: List[List] = []
    for chunk in chunks:
        results.extend(dec.feed(chunk))
    return results
