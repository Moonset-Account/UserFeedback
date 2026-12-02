"""Exception types for the replayable bucket-tree module."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .model import BucketOp


class ReplayORAMError(Exception):
    """Base class for all module-level errors."""


class TapeExhaustedError(ReplayORAMError):
    """The deterministic random tape has no leaf left to consume."""

    def __init__(self, cursor: int, length: int):
        super().__init__(
            f"random tape exhausted at cursor {cursor} (tape length {length})"
        )
        self.cursor = cursor
        self.length = length


class StashCapacityError(ReplayORAMError):
    """Raised when maximal write-back leaves more staged blocks than fit.

    The session rolls every mutable client/storage-data state back to the
    snapshot taken before the failed request.  The storage audit trail is
    append-only and keeps the bucket operations that the storage side
    observed during the failed attempt (see :attr:`ops`).
    """

    def __init__(
        self,
        *,
        request_id: int,
        bid: int,
        capacity: int,
        remaining: int,
        ops: "list[BucketOp]",
        tape_cursor: int,
    ):
        super().__init__(
            "staging area overflow after deepest-first write-back: "
            f"{remaining} real blocks remain, capacity is {capacity} "
            f"(request_id={request_id}, bid={bid})"
        )
        self.request_id = request_id
        self.bid = bid
        self.capacity = capacity
        self.remaining = remaining
        self.ops = list(ops)
        self.tape_cursor = tape_cursor
