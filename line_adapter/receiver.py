"""Byte-level receiver for the sample line adapter.

The receiver consumes the synchronous byte stream in arbitrary chunks,
parses fixed-size frames, tracks the stable pointer, applies
positive/negative justifications, re-delineates after pointer
mutations (three consecutive consistent frames required) and after
explicitly signalled frame loss, and emits:

* complete containers, each byte annotated with its original frame
  position (frame index + slot index);
* gap ranges covering payload that could not be confirmed
  (lost frames, partial containers interrupted by loss or mutation,
  unconfirmed payload dropped while re-mapping, leading bytes before
  the first confirmed container head).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .format import FrameFormat

#: Number of consecutive frames with a consistent new pointer required
#: before the receiver re-delineates after a pointer mutation.
REQUIRED_CONSISTENT_FRAMES = 3

# Gap reasons.
GAP_FRAME_LOSS = "frame-loss"
GAP_TRUNCATED_BEFORE_LOSS = "truncated-frame-before-loss"
GAP_INTERRUPTED_BY_LOSS = "interrupted-by-frame-loss"
GAP_LEADING_UNCONFIRMED = "leading-unconfirmed-payload"
GAP_UNCONFIRMED_BEFORE_REMAP = "unconfirmed-payload-before-remap"


@dataclass(frozen=True)
class BytePos:
    """Original position of one payload byte: frame index + slot index."""

    frame: int
    slot: int


@dataclass(frozen=True)
class Container:
    """One complete container with the origin of every byte."""

    index: int
    data: bytes
    positions: tuple[BytePos, ...]


@dataclass(frozen=True)
class Gap:
    """A range of payload bytes that could not be confirmed."""

    reason: str
    positions: tuple[BytePos, ...]

    @property
    def start(self) -> Optional[BytePos]:
        return self.positions[0] if self.positions else None

    @property
    def end(self) -> Optional[BytePos]:
        return self.positions[-1] if self.positions else None


class LineReceiver:
    """Byte-level receiving side of the sample line adapter."""

    def __init__(self, fmt: FrameFormat):
        self.fmt = fmt
        self._buf = bytearray()
        self._frame_index = 0              # index of the next frame to parse
        self._aligned = False              # currently delineating containers
        self._ever_aligned = False
        self._expected: Optional[int] = None   # pointer expected in next frame
        self._loss_pending = 0             # frames lost just before next frame
        self._confirm: Optional[dict] = None   # mutation confirmation state
        self._partial = bytearray()        # current incomplete container
        self._partial_pos: list[BytePos] = []
        self._stable: Optional[int] = None
        self._containers: list[Container] = []
        self._gaps: list[Gap] = []

    # ------------------------------------------------------------------ API

    def feed(self, data: bytes) -> None:
        """Consume an arbitrary chunk of the synchronous byte stream."""
        self._buf += bytes(data)
        while len(self._buf) >= self.fmt.frame_len:
            raw = bytes(self._buf[: self.fmt.frame_len])
            del self._buf[: self.fmt.frame_len]
            self._handle_frame(raw)

    def feed_frame_loss(self, count: int = 1) -> None:
        """Signal that ``count`` whole frames were lost on the line.

        The lost frames occupy frame indices and their slot ranges are
        reported as a gap.  Any incomplete container is interrupted and
        reported as a gap as well.  The next frame received afterwards
        is accepted immediately if its pointer is plausible (a change
        of at most ``count`` steps in either direction, explainable by
        justifications inside the lost frames); an unrelated pointer
        starts the three-frame confirmation procedure instead.
        """
        if count < 1:
            raise ValueError("count must be >= 1")
        if self._buf:
            # Torn frame bytes cannot be attributed to a frame index.
            self._add_gap(GAP_TRUNCATED_BEFORE_LOSS, ())
            self._buf.clear()
        self._flush_partial(GAP_INTERRUPTED_BY_LOSS)
        positions = tuple(
            BytePos(f, s)
            for f in range(self._frame_index, self._frame_index + count)
            for s in range(self.fmt.slots_per_frame)
        )
        self._add_gap(GAP_FRAME_LOSS, positions)
        self._frame_index += count
        if self._confirm is not None:
            self._gap_confirmation_buffer()
        self._aligned = False
        self._loss_pending = count

    @property
    def containers(self) -> tuple[Container, ...]:
        """Complete containers emitted so far, in order."""
        return tuple(self._containers)

    @property
    def gaps(self) -> tuple[Gap, ...]:
        """Gap ranges reported so far, in order."""
        return tuple(self._gaps)

    @property
    def aligned(self) -> bool:
        """True while container delineation is established."""
        return self._aligned

    @property
    def stable_pointer(self) -> Optional[int]:
        """Current stable pointer, or None while not aligned."""
        return self._stable if self._aligned else None

    @property
    def frames_seen(self) -> int:
        """Number of frame slots accounted for, including lost frames."""
        return self._frame_index

    @property
    def buffered_bytes(self) -> int:
        """Bytes fed but not yet forming a complete frame."""
        return len(self._buf)

    @property
    def pending_confirmation(self) -> int:
        """Consistent frames collected towards a pending re-map (0..3)."""
        return len(self._confirm["frames"]) if self._confirm else 0

    # ------------------------------------------------------------- frames

    def _handle_frame(self, raw: bytes) -> None:
        fidx = self._frame_index
        self._frame_index += 1
        code, pointer = self.fmt.decode_header(raw[0])
        payload = tuple(
            (BytePos(fidx, s), raw[1 + s]) for s in self.fmt.payload_slots(code)
        )

        if self._aligned:
            if pointer == self._expected:
                self._consume(payload)
                self._expected = self.fmt.next_pointer(pointer, code)
                self._stable = pointer
                return
            # Mutation to an unrelated pointer: the unconfirmed payload
            # held so far becomes a gap; collect consistent frames.
            self._flush_partial(GAP_UNCONFIRMED_BEFORE_REMAP)
            self._begin_confirmation(code, pointer, payload)
            return

        if self._confirm is not None:
            self._continue_confirmation(code, pointer, payload)
            return

        if not self._ever_aligned or self._plausible_after_loss(pointer):
            self._align(code, pointer, payload)
            return
        self._begin_confirmation(code, pointer, payload)

    def _plausible_after_loss(self, pointer: int) -> bool:
        if self._expected is None:
            return True
        c = self.fmt.container_len
        delta = (pointer - self._expected) % c
        return delta <= self._loss_pending or (c - delta) <= self._loss_pending

    def _align(self, code: int, pointer: int, payload) -> None:
        """(Re-)establish delineation starting at this frame's pointer."""
        self._confirm = None
        self._aligned = True
        self._ever_aligned = True
        self._loss_pending = 0
        leading = payload[:pointer]
        if leading:
            self._add_gap(
                GAP_LEADING_UNCONFIRMED, tuple(pos for pos, _ in leading)
            )
        self._consume(payload[pointer:])
        self._expected = self.fmt.next_pointer(pointer, code)
        self._stable = pointer

    # ------------------------------------------------------- confirmation

    def _begin_confirmation(self, code: int, pointer: int, payload) -> None:
        self._aligned = False
        self._confirm = {
            "frames": [(code, pointer, payload)],
            "last_code": code,
            "last_pointer": pointer,
        }

    def _continue_confirmation(self, code: int, pointer: int, payload) -> None:
        expected = self.fmt.next_pointer(
            self._confirm["last_pointer"], self._confirm["last_code"]
        )
        if pointer != expected:
            # Inconsistent: buffered unconfirmed payload becomes a gap
            # and confirmation restarts from this frame.
            self._gap_confirmation_buffer()
            self._begin_confirmation(code, pointer, payload)
            return
        self._confirm["frames"].append((code, pointer, payload))
        self._confirm["last_code"] = code
        self._confirm["last_pointer"] = pointer
        if len(self._confirm["frames"]) < REQUIRED_CONSISTENT_FRAMES:
            return
        frames = self._confirm["frames"]
        self._confirm = None
        # Re-delineate: the first container head sits at the confirmed
        # pointer of the first consistent frame.
        first_pointer = frames[0][1]
        leading = frames[0][2][:first_pointer]
        if leading:
            self._add_gap(
                GAP_LEADING_UNCONFIRMED, tuple(pos for pos, _ in leading)
            )
        self._consume(frames[0][2][first_pointer:])
        for _, _, pl in frames[1:]:
            self._consume(pl)
        self._aligned = True
        self._loss_pending = 0
        last_code, last_pointer = frames[-1][0], frames[-1][1]
        self._expected = self.fmt.next_pointer(last_pointer, last_code)
        self._stable = last_pointer

    def _gap_confirmation_buffer(self) -> None:
        positions = tuple(
            pos for _, _, pl in self._confirm["frames"] for pos, _ in pl
        )
        self._confirm = None
        if positions:
            self._add_gap(GAP_UNCONFIRMED_BEFORE_REMAP, positions)

    # ------------------------------------------------------------ output

    def _consume(self, payload) -> None:
        for pos, byte in payload:
            self._partial.append(byte)
            self._partial_pos.append(pos)
            if len(self._partial) == self.fmt.container_len:
                self._containers.append(
                    Container(
                        index=len(self._containers),
                        data=bytes(self._partial),
                        positions=tuple(self._partial_pos),
                    )
                )
                self._partial.clear()
                self._partial_pos.clear()

    def _flush_partial(self, reason: str) -> None:
        if self._partial:
            self._add_gap(reason, tuple(self._partial_pos))
            self._partial.clear()
            self._partial_pos.clear()

    def _add_gap(self, reason: str, positions: tuple) -> None:
        self._gaps.append(Gap(reason=reason, positions=positions))
