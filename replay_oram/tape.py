"""Deterministic input random tape.

The tape is the *only* source of leaf choices in the engine.  It is a
finite, ordered sequence of leaf integers supplied by the caller, plus a
mutable cursor.  Snapshotting/restoring the cursor makes a failed request
replayable with exactly the same input.
"""

from __future__ import annotations

from collections.abc import Sequence

from .errors import TapeExhaustedError


class RandomTape:
    def __init__(self, leaves: Sequence[int] = ()):
        if isinstance(leaves, (str, bytes)):
            raise TypeError("tape must be a sequence of leaf ints, not a string/bytes")
        self._leaves: tuple[int, ...] = tuple(leaves)
        for value in self._leaves:
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"tape leaf must be an int, got {type(value)!r}")
            if value < 0:
                raise ValueError(f"tape leaf must be non-negative, got {value}")
        self.cursor: int = 0

    @property
    def leaves(self) -> tuple[int, ...]:
        """The full immutable tape contents."""
        return self._leaves

    @property
    def length(self) -> int:
        return len(self._leaves)

    @property
    def remaining(self) -> int:
        return len(self._leaves) - self.cursor

    def snapshot_cursor(self) -> int:
        return self.cursor

    def restore_cursor(self, cursor: int) -> None:
        if not 0 <= cursor <= len(self._leaves):
            raise ValueError(f"cannot restore cursor {cursor} on tape of length {len(self._leaves)}")
        self.cursor = cursor

    def next_leaf(self, num_leaves: int) -> int:
        """Consume and return the next tape leaf, validated against the tree."""
        if self.cursor >= len(self._leaves):
            raise TapeExhaustedError(self.cursor, len(self._leaves))
        leaf = self._leaves[self.cursor]
        self.cursor += 1
        if leaf >= num_leaves:
            raise ValueError(
                f"tape leaf {leaf} out of range for tree with {num_leaves} leaves"
            )
        return leaf

    def __repr__(self) -> str:
        return f"RandomTape(leaves={self._leaves!r}, cursor={self.cursor})"
