"""Length-prefixed stream framer for the P17 wire protocol.

Wire layout (a stream of ASCII bytes, frames laid back to back):

* A 4-byte ASCII hex header ``HHHH`` is read first.
* Header value 0 -> flush marker (``['flush']``), no payload.
* Header value 1 -> checkpoint marker (``['checkpoint']``), no payload.
* Header value >= 4 -> data frame whose *total* on-wire size (header
  included) is the header value; the following ``value - 4`` bytes are
  the raw payload and the event is ``['frame', payload.hex()]``.

The header value is the only thing that locates a frame boundary.  The
payload itself may contain any bytes, including the four ASCII zeroes
``0000`` (the raw frame body even starts with them); scanning the buffer
for marker bytes instead of honouring the declared length is exactly the
bug that turns ordinary empty frames into flush events.

A framer is incremental: each :meth:`Framer.feed` call only emits events
for frames that are fully present, so a half frame (even a half length
header) can never surface early.  State that has not yet formed a
complete event fits in ``MAX_TRANSFER_BYTES`` bytes, which is the most a
receiver process may have to take over when the receiver is restarted at
an arbitrary cut point.
"""

import base64

MAX_TRANSFER_BYTES = 96


class ProtocolError(ValueError):
    """Raised when bytes that cannot be a valid frame header arrive."""


class Framer:
    """Stateful, resumable consumer of one P17 byte stream."""

    def __init__(self):
        self._buf = bytearray()      # bytes not yet part of a complete event
        self._offset = 0             # raw wire bytes already consumed

    @property
    def offset(self):
        """Number of confirmed (already emitted) raw wire bytes."""
        return self._offset

    @property
    def pending_bytes(self):
        """Bytes held while waiting for the rest of a frame."""
        return len(self._buf)

    def feed(self, chunk):
        """Feed one arbitrary chunk of wire bytes; return completed events.

        Each returned event is ``[absolute_wire_offset, [name, ...payload]]``
        and is emitted in the same call in which its final byte arrives.
        Offsets stay absolute across process handoffs because the confirmed
        byte count travels with the restored state.
        """
        if isinstance(chunk, str):
            chunk = chunk.encode("ascii")
        start = self._offset
        self._buf.extend(chunk)
        out = []
        view = self._buf
        pos = 0
        n = len(view)
        while True:
            # A full frame always starts with its 4-byte length header.
            if n - pos < 4:
                break
            try:
                value = int(bytes(view[pos:pos + 4]), 16)
            except ValueError as exc:  # pragma: no cover - non-hex input
                raise ProtocolError("invalid length header") from exc
            if value == 0:
                pos += 4
                out.append([start + pos, ["flush"]])
                continue
            if value == 1:
                pos += 4
                out.append([start + pos, ["checkpoint"]])
                continue
            if value < 4:
                raise ProtocolError(
                    "length header %d is neither a marker nor a data frame"
                    % value
                )
            if n - pos < value:
                # Full data frame not here yet; keep the header too.
                break
            payload = bytes(view[pos + 4:pos + value])
            pos += value
            out.append([start + pos, ["frame", payload.hex()]])
        if pos:
            del self._buf[:pos]
            self._offset += pos
        return out

    def snapshot(self):
        """JSON-serializable state for handing the stream to a new process."""
        return {
            "buf_base64": base64.b64encode(bytes(self._buf)).decode("ascii"),
            "offset": self._offset,
        }

    @classmethod
    def restore(cls, state):
        """Rebuild a framer from :meth:`snapshot` output."""
        framer = cls()
        framer._buf = bytearray(base64.b64decode(state["buf_base64"]))
        framer._offset = state["offset"]
        return framer


def hand_off(framer):
    """Transfer a live stream to a replacement receiver process.

    Returns ``(new_framer, raw_bytes)``.  Only the unconsumed tail is
    handed over; bytes that already produced events stay confirmed and
    can never be read again.
    """
    state = framer.snapshot()
    raw = base64.b64decode(state["buf_base64"])
    if len(raw) > MAX_TRANSFER_BYTES:
        raise ProtocolError(
            "handoff needs %d bytes, limit is %d"
            % (len(raw), MAX_TRANSFER_BYTES)
        )
    return Framer.restore(state), raw
