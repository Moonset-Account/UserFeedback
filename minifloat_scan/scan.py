"""Prefix-scan operator over a tiny custom float format.

The baseline semantics is a strict in-order scan: starting from an initial
accumulator (positive zero by default) each input row is added and the result
is rounded once (round-to-nearest-even).  Once an invalid operation happens
(infinity cancellation), the invalid state is sticky and every later result
stays invalid.

Parallel readers build one :class:`BlockSummary` per block from the raw rows.
Summaries can be merged in block order and can resume from *any legal initial
value*, because a summary stores its decoded rows and replays them locally.
Replacing one block only re-reads that block's original rows; all other block
summaries and their read counts stay untouched.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from .format import FINITE, INVALID, FloatValue, MiniFloat


class RowSource:
    """A re-readable source of raw rows for a single block.

    ``read_rows`` returns a fresh list every time, so a block replacement only
    re-reads that block's own source.  The call counter lets tests prove that
    replacing block B never re-reads the sources of the other blocks.
    """

    def __init__(self, rows: Sequence[str], name: str = "source") -> None:
        self._rows = list(rows)
        self.name = name
        self.read_count = 0

    def read_rows(self) -> list[str]:
        self.read_count += 1
        return list(self._rows)


class BlockSummary:
    """Summary of one independently scanned block.

    It keeps the decoded original rows (the block's raw material) plus the
    cached results of scanning them from the default initial value (+0), so
    ordinary prefix queries never re-read the source.
    """

    def __init__(
        self,
        fmt: MiniFloat,
        rows: Sequence[str],
        block_id: object = None,
    ) -> None:
        self.fmt = fmt
        self.block_id = block_id
        self._values: list[FloatValue] = [fmt.decode(r) for r in rows]
        self._default_states: list[FloatValue] = self._run(
            FloatValue.finite(0, False), None, check_initial=False
        )

    # ------------------------------------------------------------- internals
    @staticmethod
    def _check_legal_initial(initial: FloatValue) -> None:
        if initial.kind == INVALID:
            raise ValueError(
                "a legal initial value must not be the invalid state"
            )

    def _run(
        self,
        initial: FloatValue,
        limit: Optional[int],
        check_initial: bool,
    ) -> list[FloatValue]:
        # Caller-supplied initial values must be legal; an INVALID accumulator
        # arriving from the previous block during a merge is valid and sticky.
        if check_initial:
            self._check_legal_initial(initial)
        states: list[FloatValue] = []
        acc = initial
        upper = len(self._values) if limit is None else min(limit, len(self._values))
        for i in range(upper):
            acc = self.fmt.add(acc, self._values[i])
            states.append(acc)
        return states

    # ------------------------------------------------------------- properties
    @property
    def rows(self) -> tuple[FloatValue, ...]:
        """Decoded original rows of this block (read-only view)."""
        return tuple(self._values)

    def __len__(self) -> int:
        return len(self._values)

    # ------------------------------------------------------------------ runs
    def run(
        self,
        initial: Optional[FloatValue] = None,
        limit: Optional[int] = None,
    ) -> list[FloatValue]:
        """Replay the block from any legal initial value."""
        if initial is None:
            if limit is None:
                return list(self._default_states)
            initial = FloatValue.finite(0, False)
        self._check_legal_initial(initial)
        return self._run(initial, limit, check_initial=False)

    def prefix_state(
        self,
        length: int,
        initial: Optional[FloatValue] = None,
        check_initial: bool = True,
    ) -> FloatValue:
        """State after the first ``length`` rows of the block."""
        if not 0 <= length <= len(self._values):
            raise IndexError("length out of block range")
        if length == 0:
            if initial is None:
                return FloatValue.finite(0, False)
            if check_initial:
                self._check_legal_initial(initial)
            return initial
        if initial is None:
            return self._default_states[length - 1]
        if check_initial:
            self._check_legal_initial(initial)
        return self._run(
            initial, length, check_initial=False
        )[-1]

    def prefix_bitstring(
        self,
        length: int,
        initial: Optional[FloatValue] = None,
    ) -> str:
        """Raw result bit string after the first ``length`` rows of the block."""
        return self.fmt.encode(self.prefix_state(length, initial))

    # --------------------------------------------------------------- invalid
    def first_invalid_row(self) -> Optional[int]:
        """Local 0-based row index where this block first goes invalid."""
        for i, state in enumerate(self._default_states):
            if state.kind == INVALID:
                return i
        return None


def merge_block_summaries(
    fmt: MiniFloat,
    blocks: Sequence[BlockSummary],
    initial: Optional[FloatValue] = None,
) -> list[FloatValue]:
    """Merge summaries in block order, continuing from a legal initial value.

    This is the associative-style merge primitive: no block source is read;
    only the already-built summaries are replayed through the format adder.
    """
    if initial is not None and initial.kind == INVALID:
        raise ValueError(
            "a legal initial value must not be the invalid state"
        )
    acc = (
        FloatValue.finite(0, False) if initial is None else initial
    )
    out: list[FloatValue] = []
    for block in blocks:
        if block.fmt is not fmt:
            raise ValueError("all blocks must use the same MiniFloat format")
        for value in block.rows:
            acc = fmt.add(acc, value)
            out.append(acc)
    return out


class ParallelScan:
    """Mergeable parallel scan over named blocks of raw bit-string rows.

    Rows are addressed globally with 0-based indices; block boundaries are
    stored in insertion order.  The default initial accumulator is +0.
    """

    def __init__(self, fmt: MiniFloat) -> None:
        self.fmt = fmt
        self._blocks: list[BlockSummary] = []
        self._sources: dict[object, RowSource] = {}
        self._auto_id = 0

    # ------------------------------------------------------------ block mgmt
    def add_block(
        self,
        rows: Sequence[str],
        block_id: object = None,
        source: Optional[RowSource] = None,
    ) -> object:
        """Build a block summary from raw rows and append it."""
        if block_id is None:
            block_id = f"block-{self._auto_id}"
            self._auto_id += 1
        if any(b.block_id == block_id for b in self._blocks):
            raise ValueError(f"duplicate block_id: {block_id!r}")
        summary = BlockSummary(self.fmt, rows, block_id)
        self._blocks.append(summary)
        if source is not None:
            self._sources[block_id] = source
        return block_id

    def add_block_from_source(self, source: RowSource) -> object:
        """Build a block summary by reading one block's own source once."""
        block_id = f"block-{self._auto_id}"
        self._auto_id += 1
        rows = source.read_rows()
        summary = BlockSummary(self.fmt, rows, block_id)
        self._blocks.append(summary)
        self._sources[block_id] = source
        return block_id

    def replace_block(
        self,
        block_id: object,
        rows: Sequence[str],
    ) -> None:
        """Replace one block's summary; every other block stays untouched."""
        for pos, block in enumerate(self._blocks):
            if block.block_id == block_id:
                self._blocks[pos] = BlockSummary(self.fmt, rows, block_id)
                return
        raise KeyError(f"unknown block_id: {block_id!r}")

    def replace_block_from_source(self, block_id: object) -> None:
        """Re-read only the named block's original source and rebuild it."""
        source = self._sources.get(block_id)
        if source is None:
            raise KeyError(f"no registered source for block_id: {block_id!r}")
        self.replace_block(block_id, source.read_rows())

    @property
    def block_ids(self) -> tuple[object, ...]:
        return tuple(b.block_id for b in self._blocks)

    def block_summary(self, block_id: object) -> BlockSummary:
        for block in self._blocks:
            if block.block_id == block_id:
                return block
        raise KeyError(f"unknown block_id: {block_id!r}")

    # ------------------------------------------------------------- geometry
    def _offsets(self) -> list[int]:
        offsets = [0]
        for block in self._blocks:
            offsets.append(offsets[-1] + len(block))
        return offsets

    def __len__(self) -> int:
        return self._offsets()[-1]

    def _locate(self, row_index: int) -> tuple[int, int]:
        offsets = self._offsets()
        if not 0 <= row_index < offsets[-1]:
            raise IndexError("row index out of range")
        lo, hi = 0, len(self._blocks)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if offsets[mid] <= row_index:
                lo = mid
            else:
                hi = mid
        return lo, row_index - offsets[lo]

    # ---------------------------------------------------------------- queries
    def prefix_state(
        self,
        length: int,
        initial: Optional[FloatValue] = None,
    ) -> FloatValue:
        """State after the first ``length`` global rows (0-based length)."""
        total = len(self)
        if not 0 <= length <= total:
            raise IndexError("prefix length out of range")
        if initial is not None and initial.kind == INVALID:
            raise ValueError(
                "a legal initial value must not be the invalid state"
            )
        acc = (
            FloatValue.finite(0, False) if initial is None else initial
        )
        remaining = length
        for block in self._blocks:
            if remaining == 0:
                break
            take = min(remaining, len(block))
            # The accumulator may already be invalid from an earlier block;
            # that is a propagated state, not a caller-supplied initial value.
            acc = block.prefix_state(take, acc, check_initial=False)
            remaining -= take
        return acc

    def prefix_bitstring(
        self,
        length: int,
        initial: Optional[FloatValue] = None,
    ) -> str:
        """Raw result bit string for the prefix of the given global length."""
        return self.fmt.encode(self.prefix_state(length, initial))

    def all_states(
        self,
        initial: Optional[FloatValue] = None,
    ) -> list[FloatValue]:
        """Full scan result, one state per global row."""
        if initial is not None and initial.kind == INVALID:
            raise ValueError(
                "a legal initial value must not be the invalid state"
            )
        acc = (
            FloatValue.finite(0, False) if initial is None else initial
        )
        out: list[FloatValue] = []
        for block in self._blocks:
            for value in block.rows:
                acc = self.fmt.add(acc, value)
                out.append(acc)
        return out

    def all_bitstrings(
        self,
        initial: Optional[FloatValue] = None,
    ) -> list[str]:
        return [self.fmt.encode(v) for v in self.all_states(initial)]

    # --------------------------------------------------------------- invalid
    def first_invalid_row(self) -> Optional[int]:
        """Earliest global 0-based row whose result is invalid, else None."""
        acc = FloatValue.finite(0, False)
        index = 0
        for block in self._blocks:
            for value in block.rows:
                acc = self.fmt.add(acc, value)
                if acc.kind == INVALID:
                    return index
                index += 1
        return None

    def first_invalid_row_one_based(self) -> Optional[int]:
        """Earliest invalid row as a 1-based number, else None."""
        idx = self.first_invalid_row()
        return None if idx is None else idx + 1
