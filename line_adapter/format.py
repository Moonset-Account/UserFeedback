"""Wire frame format of the sample line adapter.

One synchronous frame, in line order:

    +--------+----------------------+----------+----------+
    | header | normal slots (N)     | PJO slot | NJO slot |
    +--------+----------------------+----------+----------+

* header: 1 byte.  Bits 7-6 hold the justification code applied by
  *this* frame (0 = none, 1 = positive, 2 = negative; 3 reserved).
  Bits 5-0 hold the stable pointer of this frame, i.e. the cyclic
  offset of the first container head in this frame relative to the
  start of the normal payload slots (mod ``container_len``).
* normal slots: always carry payload.
* PJO (positive justification opportunity) slot: carries payload in
  normal and negative-justification frames; it is skipped (stuffed)
  when the frame applies a positive justification.
* NJO (extra negative justification) slot: carries payload only when
  the frame applies a negative justification; stuffed otherwise.

A normal frame therefore takes ``normal_slots + 1`` payload bytes,
which must be an integer multiple of the container length.  A positive
justification takes one byte fewer, a negative justification one byte
more, which shifts the *subsequent* stable pointer by +1 / -1
(mod ``container_len``) respectively.
"""
from __future__ import annotations

from dataclasses import dataclass

CODE_NONE = 0
CODE_POSITIVE = 1
CODE_NEGATIVE = 2

_ACTION_TO_CODE = {
    "none": CODE_NONE,
    "positive": CODE_POSITIVE,
    "negative": CODE_NEGATIVE,
}
_CODE_TO_ACTION = {v: k for k, v in _ACTION_TO_CODE.items()}


def action_to_code(action: str) -> int:
    """Map a justification action name to its wire code."""
    try:
        return _ACTION_TO_CODE[action]
    except KeyError:
        raise ValueError(f"unknown justification action: {action!r}") from None


def code_to_action(code: int) -> str:
    """Map a wire justification code to its action name."""
    try:
        return _CODE_TO_ACTION[code]
    except KeyError:
        raise ValueError(f"unknown justification code: {code!r}") from None


@dataclass(frozen=True)
class FrameFormat:
    """Static description of the sample frame layout."""

    normal_slots: int
    container_len: int

    def __post_init__(self) -> None:
        if self.normal_slots < 1:
            raise ValueError("normal_slots must be >= 1")
        if not 1 <= self.container_len <= 64:
            raise ValueError("container_len must be in 1..64 (6-bit pointer field)")
        if (self.normal_slots + 1) % self.container_len != 0:
            raise ValueError(
                "normal payload per frame (normal_slots + 1) must be an "
                "integer multiple of container_len"
            )

    # -- slot layout -----------------------------------------------------

    @property
    def pjo_slot(self) -> int:
        """Slot index of the positive justification opportunity slot."""
        return self.normal_slots

    @property
    def njo_slot(self) -> int:
        """Slot index of the extra negative justification slot."""
        return self.normal_slots + 1

    @property
    def slots_per_frame(self) -> int:
        return self.normal_slots + 2

    @property
    def frame_len(self) -> int:
        """Wire bytes per frame: 1 header byte + all slots."""
        return 1 + self.slots_per_frame

    @property
    def normal_payload(self) -> int:
        """Payload bytes taken by a normal (no justification) frame."""
        return self.normal_slots + 1

    # -- justification semantics -----------------------------------------

    def payload_count(self, code: int) -> int:
        """Payload bytes taken by a frame applying ``code``."""
        if code == CODE_NONE:
            return self.normal_payload
        if code == CODE_POSITIVE:
            return self.normal_payload - 1
        if code == CODE_NEGATIVE:
            return self.normal_payload + 1
        raise ValueError(f"invalid justification code: {code!r}")

    def payload_slots(self, code: int) -> list[int]:
        """Slot indices (in line order) that carry payload for ``code``."""
        slots = list(range(self.normal_slots))
        if code == CODE_NONE:
            slots.append(self.pjo_slot)
        elif code == CODE_POSITIVE:
            pass  # opportunity slot skipped
        elif code == CODE_NEGATIVE:
            slots.append(self.pjo_slot)
            slots.append(self.njo_slot)
        else:
            raise ValueError(f"invalid justification code: {code!r}")
        return slots

    def next_pointer(self, pointer: int, code: int) -> int:
        """Stable pointer expected in the *next* frame.

        A positive justification shifts the subsequent pointer by +1,
        a negative justification by -1 (both mod container_len).
        """
        if code == CODE_POSITIVE:
            return (pointer + 1) % self.container_len
        if code == CODE_NEGATIVE:
            return (pointer - 1) % self.container_len
        if code == CODE_NONE:
            return pointer
        raise ValueError(f"invalid justification code: {code!r}")

    # -- header coding -----------------------------------------------------

    def encode_header(self, code: int, pointer: int) -> int:
        if code not in (CODE_NONE, CODE_POSITIVE, CODE_NEGATIVE):
            raise ValueError(f"invalid justification code: {code!r}")
        if not 0 <= pointer < self.container_len:
            raise ValueError(
                f"pointer {pointer} out of range 0..{self.container_len - 1}"
            )
        return (code << 6) | pointer

    def decode_header(self, byte: int) -> tuple[int, int]:
        """Split a header byte into (justification code, stable pointer)."""
        code = (byte >> 6) & 0x03
        pointer = byte & 0x3F
        if code == 0x03:
            raise ValueError("reserved justification code 3 in frame header")
        if pointer >= self.container_len:
            raise ValueError(
                f"pointer {pointer} out of range 0..{self.container_len - 1}"
            )
        return code, pointer
