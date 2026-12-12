"""Two-lane credit-gated multiplexer over a shared, line-framed connection.

Wire protocol (one ASCII record per line, terminated by ``\\n``):

* ``D <lane> <value>`` -- deposit a token carrying ``value`` on ``lane``.
* ``C <lane> <amount>`` -- add ``amount`` credit to ``lane``.

Lanes are independent.  Every lane owns a FIFO queue of deposited tokens and a
non-negative credit balance.  A token becomes *emittable* the instant its lane
holds both a queued token and positive credit; emission consumes exactly one
unit of credit.  A deposit made while credit is already available is therefore
emitted inside the same fed block ("when the condition is met, the token shows
up in the current block").  A credit record drains as many already-queued
tokens as it can pay for, in queue order.

The two lanes only share output ordering; a slow, credit-starved lane never
blocks a lane whose tokens are ready.  Output events land in one shared stream
in emission order.

Reader handoff
==============
A reader may be switched in the middle of a credit row.  The handoff snapshot
carries every piece of data the new connection still needs:

* the partial, not-yet-newline-terminated line (raw bytes, unprocessed), and
* every queued, not-yet-emitted token, re-encoded as its canonical deposit
  line, plus the per-lane credit balances.

The snapshot is length-prefixed (LEB128 / vint) and capped at
``MAX_CARRY_BYTES`` (192 bytes), framing included.  The old connection never
participates in recovery: once detached it is permanently retired and refuses
to be fed again.
"""


def vint(x):
    """Unsigned LEB128, byte-for-byte compatible with the reference helper."""
    b = bytearray()
    while x >= 128:
        b.append((x & 127) | 128)
        x >>= 7
    b.append(x)
    return bytes(b)


def read_vint(buf, pos=0):
    """Read one LEB128 at ``pos``; return ``(value, next_pos)``."""
    shift = 0
    result = 0
    while True:
        byte = buf[pos]
        pos += 1
        result |= (byte & 127) << shift
        if not byte & 128:
            return result, pos
        shift += 7


def zigzag(x):
    return (x << 1) if x >= 0 else ((-x) << 1) - 1


def unzigzag(u):
    return u >> 1 if not (u & 1) else -((u >> 1) + 1)


MAX_CARRY_BYTES = 192

_TAG_PARTIAL = 1   # raw, incomplete line bytes
_TAG_DEPOSIT = 2   # queued token: lane + zigzag(value)
_TAG_CREDIT = 3    # lane credit balance


class OldConnectionError(RuntimeError):
    """A connection retired by a reader switch was reused."""


class CarryOverflow(ValueError):
    """A reader handoff would carry more than ``MAX_CARRY_BYTES``."""


class CreditMux:
    """Streaming parser/demultiplexer for the two-lane credit protocol."""

    def __init__(self, max_carry=MAX_CARRY_BYTES):
        self.credit = [0, 0]          # non-negative credit per lane
        self.queues = [[], []]        # FIFO token values per lane
        self._buf = bytearray()       # partial-line bytes, never processed
        self._received = 0            # total bytes handed to this connection
        self.offset = 0               # global wire bytes fully processed
        self.events = []              # [[abs_offset, ['token', lane, val]]]
        self.max_carry = max_carry
        self._detached = False        # old connection retired?

    # ------------------------------------------------------------------ #
    # Feeding
    # ------------------------------------------------------------------ #
    def feed(self, chunk):
        """Feed a chunk of wire bytes; return the events emitted by this call.

        Only complete, newline-terminated records are processed.  A trailing
        partial line stays buffered and is never interpreted, so a credit row
        that has not fully arrived cannot spend credit (no token is emitted
        twice and no phantom token appears).
        """
        if self._detached:
            raise OldConnectionError(
                "this connection was detached by a reader switch; it cannot "
                "participate in recovery")
        if chunk is None:
            return []
        if isinstance(chunk, str):
            chunk = chunk.encode()

        self._received += len(chunk)
        self._buf.extend(chunk)

        emitted = []
        while True:
            nl = self._buf.find(b"\n")
            if nl < 0:
                break
            line = bytes(self._buf[:nl])
            del self._buf[: nl + 1]
            # Fully processed wire position = every byte this connection has
            # received minus the unprocessed tail.  Bytes inherited through a
            # handoff are already part of the supplied wire_offset, so the
            # global offset is continuous and never double counts them.
            self.offset = self._received - len(self._buf)
            self._process_line(line, emitted)
        self.events.extend(emitted)
        return emitted

    def _process_line(self, line, emitted):
        parts = line.split()
        kind = parts[0]
        lane = int(parts[1])
        if kind == b"D":
            self.queues[lane].append(int(parts[2]))
        elif kind == b"C":
            # Credit is applied once, atomically, when the full row arrives.
            self.credit[lane] += int(parts[2])
        else:
            raise ValueError("unknown record: %r" % line)

        # Drain this lane only.  The other lane is untouched, so a
        # credit-starved ("slow") lane cannot head-of-line-block a ready one.
        while self.credit[lane] > 0 and self.queues[lane]:
            self.credit[lane] -= 1
            value = self.queues[lane].pop(0)
            emitted.append([self.offset, ["token", lane, value]])

    # ------------------------------------------------------------------ #
    # Reader handoff
    # ------------------------------------------------------------------ #
    def snapshot(self):
        """Build the self-describing, length-prefixed handoff snapshot."""
        out = bytearray()
        if self._buf:
            payload = bytes(self._buf)
            out += vint(_TAG_PARTIAL) + vint(len(payload)) + payload
        for lane, values in enumerate(self.queues):
            for value in values:
                body = vint(lane) + vint(zigzag(value))
                out += vint(_TAG_DEPOSIT) + vint(len(body)) + body
        for lane, balance in enumerate(self.credit):
            if balance:
                body = vint(lane) + vint(balance)
                out += vint(_TAG_CREDIT) + vint(len(body)) + body
        return vint(len(out)) + bytes(out)

    def carry_size(self):
        """Total bytes a handoff would take, framing and un-emitted tokens."""
        return len(self.snapshot())

    def switch_reader(self):
        """Detach the current reader and return the recovery snapshot.

        Raises :class:`CarryOverflow` if the carried data, including every
        un-emitted token, exceeds the byte budget; on overflow the connection
        is left fully intact and attached.
        """
        if self._detached:
            raise OldConnectionError("connection already detached")
        snap = self.snapshot()
        if len(snap) > self.max_carry:
            raise CarryOverflow(
                "reader handoff carries %d bytes (> %d)"
                % (len(snap), self.max_carry))
        self._detached = True
        return snap

    @classmethod
    def restore(cls, snapshot, wire_offset=0, max_carry=MAX_CARRY_BYTES):
        """Reconstruct a live connection from a ``switch_reader`` snapshot.

        ``wire_offset`` is the global wire position of the retired
        connection; the new connection continues numbering events from it so
        offsets stay aligned with an unbroken stream.
        """
        mux = cls(max_carry=max_carry)
        total, pos = read_vint(snapshot, 0)
        end = pos + total
        while pos < end:
            tag, pos = read_vint(snapshot, pos)
            blen, pos = read_vint(snapshot, pos)
            body = snapshot[pos: pos + blen]
            pos += blen
            if tag == _TAG_PARTIAL:
                mux._buf.extend(body)
            elif tag == _TAG_DEPOSIT:
                lane, p = read_vint(body, 0)
                zz, _ = read_vint(body, p)
                mux.queues[lane].append(unzigzag(zz))
            elif tag == _TAG_CREDIT:
                lane, p = read_vint(body, 0)
                balance, _ = read_vint(body, p)
                mux.credit[lane] = balance
            else:
                raise ValueError("unknown snapshot tag %d" % tag)
        # Seed the received counter so that
        #   offset = received - len(unprocessed buffer)
        # reproduces the retired connection's wire position.  The inherited
        # partial line is therefore counted exactly once, never again.
        mux._received = wire_offset + len(mux._buf)
        mux.offset = wire_offset
        return mux
