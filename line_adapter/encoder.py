"""Sample transmitter for the line adapter.

This is the encoding counterpart used to build synthetic line traffic
(e.g. in tests and demos).  It packs a container byte stream into
frames, applies scheduled justifications, keeps the stable pointer
book-keeping and can slip source bytes to force an unrelated pointer
(pointer mutation).
"""
from __future__ import annotations

from .format import FrameFormat, action_to_code


class LineEncoder:
    """Stateful sample transmitter.

    ``pointer`` is the stable pointer that the *next* emitted frame
    will carry.  ``log`` records, per emitted frame, the action, the
    pointer and the (slot, byte) payload mapping, so tests can derive
    expectations independently of the receiver.
    """

    STUFF_BYTE = 0xFF

    def __init__(self, fmt: FrameFormat, initial_pointer: int = 0):
        if not 0 <= initial_pointer < fmt.container_len:
            raise ValueError("initial_pointer out of range")
        self.fmt = fmt
        self.pointer = initial_pointer
        self._pending = bytearray()
        self.frame_index = 0
        self.log: list[dict] = []

    def push(self, data: bytes) -> None:
        """Queue container-stream bytes for transmission."""
        self._pending += bytes(data)

    @property
    def pending_bytes(self) -> int:
        return len(self._pending)

    def jump(self, new_pointer: int) -> bytes:
        """Slip source bytes so the next frame shows ``new_pointer``.

        Skipping ``s`` source bytes moves the next frame's pointer to
        ``(pointer - s) mod container_len``; the minimal non-negative
        slip is used.  Returns the skipped (lost) source bytes.
        """
        c = self.fmt.container_len
        if not 0 <= new_pointer < c:
            raise ValueError("new_pointer out of range")
        skip = (self.pointer - new_pointer) % c
        if skip > len(self._pending):
            raise ValueError("not enough pending payload to slip")
        skipped = bytes(self._pending[:skip])
        del self._pending[:skip]
        self.pointer = new_pointer
        return skipped

    def frame(self, action: str = "none") -> bytes:
        """Emit one wire frame applying the given justification action."""
        code = action_to_code(action)
        need = self.fmt.payload_count(code)
        if len(self._pending) < need:
            raise ValueError(
                f"need {need} pending payload bytes, have {len(self._pending)}"
            )
        header = self.fmt.encode_header(code, self.pointer)
        slots = bytearray([self.STUFF_BYTE] * self.fmt.slots_per_frame)
        chunk = bytes(self._pending[:need])
        del self._pending[:need]
        record = {
            "frame": self.frame_index,
            "action": action,
            "pointer": self.pointer,
            "payload": [],
        }
        for slot, byte in zip(self.fmt.payload_slots(code), chunk):
            slots[slot] = byte
            record["payload"].append((slot, byte))
        self.log.append(record)
        self.pointer = self.fmt.next_pointer(self.pointer, code)
        self.frame_index += 1
        return bytes([header]) + bytes(slots)
