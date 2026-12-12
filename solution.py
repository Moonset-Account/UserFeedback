"""Streaming decoder for the sparse acoustic track wire format (see P05.py).

Wire records:
    b'R' + size(2 LE) + value(1) -> event ['run', off, size, value]
    b'G' + size(2 LE)            -> event ['gap', off, size]
    b'Z'                         -> event ['end', off]  (and off resets to 0)

Events are reported as [stream_pos, event], where stream_pos is the number
of wire bytes consumed at the moment the record completes — identical to the
positions recorded by P05.Pack during a full replay.

Design notes (the two failure modes called out in the problem statement):

* Zero-valued runs and gaps both advance the track offset but are distinct
  record types; the decoder keys strictly on the record tag byte, so a
  'run' with value 0 is never mis-booked as a 'gap' (or dropped).
* Migration state carries the *current track offset* together with the
  absolute stream position and the (<= 3 byte) partial record header, so a
  record whose header is split across a connection migration is completed
  by the next reader with its own correct start offset — never the previous
  track's stale start — and already-reported events are never re-emitted.

The old input is released as it is consumed: the decoder retains only a
partial record header (at most 3 bytes).  A migration snapshot is therefore
only a handful of bytes, well under the 96-byte per-channel budget.
"""


def _vint(x):
    if x < 0:
        raise ValueError("vint of negative value")
    b = bytearray()
    while x >= 128:
        b.append((x & 127) | 128)
        x >>= 7
    b.append(x)
    return bytes(b)


def _read_vint(buf, i):
    x = 0
    shift = 0
    while True:
        if i >= len(buf):
            raise ValueError("truncated vint in snapshot")
        c = buf[i]
        i += 1
        x |= (c & 127) << shift
        if not c & 128:
            return x, i
        shift += 7
        if shift > 63:
            raise ValueError("oversized vint in snapshot")


class TrackDecoder:
    """Incremental parser for one channel of the acoustic track stream."""

    __slots__ = ("pending", "pos", "off")

    # Longest possible incomplete record: 'R' + 2 size bytes (value missing).
    MAX_PENDING = 3

    def __init__(self):
        self.pending = bytearray()  # bytes of one incomplete record (<= 3)
        self.pos = 0                # wire bytes fully consumed so far
        self.off = 0                # start offset within the current track

    def feed(self, data):
        """Consume a chunk of wire bytes.

        Returns every event completed by this block, in stream order; a
        segment is reported by the feed() call that supplies its final
        byte, never later.  Consumed input is released immediately.
        """
        buf = self.pending
        buf.extend(data)
        events = []
        i = 0
        n = len(buf)
        while i < n:
            tag = buf[i]
            if tag == 0x5A:  # 'Z' — track end
                events.append([self.pos + i + 1, ["end", self.off]])
                self.off = 0
                i += 1
            elif tag == 0x47:  # 'G' — gap (missing samples)
                if n - i < 3:
                    break
                sz = buf[i + 1] | (buf[i + 2] << 8)
                events.append([self.pos + i + 3, ["gap", self.off, sz]])
                self.off += sz
                i += 3
            elif tag == 0x52:  # 'R' — run of one value (0 is a real value)
                if n - i < 4:
                    break
                sz = buf[i + 1] | (buf[i + 2] << 8)
                val = buf[i + 3]
                events.append([self.pos + i + 4, ["run", self.off, sz, val]])
                self.off += sz
                i += 4
            else:
                raise ValueError("unknown record tag 0x%02x at stream %d"
                                 % (tag, self.pos + i))
        self.pos += i
        del buf[:i]  # release consumed input; keep only a partial header
        return events

    def snapshot(self):
        """Serialize everything the next reader needs (<= 96 bytes)."""
        return _vint(self.pos) + _vint(self.off) + bytes(self.pending)

    @classmethod
    def restore(cls, blob):
        """Rebuild a decoder from a snapshot taken on the old connection."""
        dec = cls()
        dec.pos, k = _read_vint(blob, 0)
        dec.off, k = _read_vint(blob, k)
        dec.pending = bytearray(blob[k:])
        if len(dec.pending) > cls.MAX_PENDING:
            raise ValueError("snapshot carries more than a partial header")
        return dec
