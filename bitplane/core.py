"""Core implementation of the bit-plane index.

Layout
------
For a column of width ``w`` (multiple of 8) and ``n`` rows, rows are split
into blocks of :data:`WORD_BITS` (64) lanes.  Every bit plane holds one
64-bit word per block; bit ``b`` of every word in ``planes[b]`` is bit
``b`` of that row.  Signed values use two's complement, so plane ``w-1``
is the sign plane.  A separate word array (``null_words``) is the null
bitmap: bit set means the row is NULL.

The module deliberately uses only the Python standard library and never
hits real storage or the network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

WORD_BITS = 64
MASK = (1 << WORD_BITS) - 1

# Statement-level overflow policies.
ROLLBACK = "rollback"
NULLIFY = "nullify"

# Predicate combinators.
ALL = "all"  # every term must match (AND of terms)
ANY = "any"  # any term may match (OR of terms)


class ArithmeticOverflowError(OverflowError):
    """Raised when a statement with the rollback policy overflows.

    No row is modified when this exception is raised; the statement is
    rolled back in full.
    """


@dataclass
class OpStats:
    """Counts of what one statement actually touched.

    ``touched_blocks`` counts blocks whose bitmap/plane words were read or
    written.  ``skipped_blocks`` counts blocks skipped without any read
    thanks to sparse selection (a block ruled out by its min/max summary or
    one with no selected lane).  ``written_blocks`` is the subset of
    touched blocks where at least one selected row existed.
    """

    touched_blocks: int = 0
    written_blocks: int = 0
    skipped_blocks: int = 0
    rows_selected: int = 0
    rows_updated: int = 0
    rows_nullified: int = 0
    extra: dict = field(default_factory=dict)

    def merge(self, other: "OpStats") -> None:
        self.touched_blocks += other.touched_blocks
        self.written_blocks += other.written_blocks
        self.skipped_blocks += other.skipped_blocks
        self.rows_selected += other.rows_selected
        self.rows_updated += other.rows_updated
        self.rows_nullified += other.rows_nullified


@dataclass(frozen=True)
class Range:
    """A closed range predicate on one column.

    A bound of ``None`` means unbounded on that side.  NULL rows never
    match a range predicate.
    """

    column: str
    low: int | None = None
    high: int | None = None

    def __post_init__(self) -> None:
        if self.low is not None and self.high is not None and self.low > self.high:
            raise ValueError("range low bound must not exceed high bound")


@dataclass(frozen=True)
class Predicate:
    """Compound range predicate.

    ``terms`` is a list of :class:`Range`; ``combinator`` is either
    :data:`ALL` (logical AND) or :data:`ANY` (logical OR).  An empty
    predicate matches every live row.
    """

    terms: Sequence[Range] = ()
    combinator: str = ALL

    def __post_init__(self) -> None:
        if self.combinator not in (ALL, ANY):
            raise ValueError("combinator must be ALL or ANY")


class BitPlaneColumn:
    """A signed fixed-width integer column stored in bit planes."""

    def __init__(self, name: str, width: int = 32):
        if width <= 0 or width % 8 != 0:
            raise ValueError("width must be a positive multiple of 8")
        self.name = name
        self.width = width
        self.planes: list[list[int]] = [[] for _ in range(width)]
        self.null_words: list[int] = []
        self.row_count = 0
        # Per-block summaries over non-null values, used by sparse scans.
        # A block without non-null rows keeps (None, None).
        self.block_min: list[int | None] = []
        self.block_max: list[int | None] = []
        self._min_val = -(1 << (width - 1))
        self._max_val = (1 << (width - 1)) - 1
        self._bias = 1 << (width - 1)
        self._plane_mask = (1 << width) - 1

    # -- basic properties ---------------------------------------------------

    @property
    def block_count(self) -> int:
        return len(self.null_words)

    def _valid(self, value: int) -> None:
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("column values must be ints")
        if not self._min_val <= value <= self._max_val:
            raise OverflowError(
                f"value {value} out of range for {self.width}-bit signed column"
            )

    def _encode(self, value: int) -> int:
        """Signed value -> native two's complement word of ``width`` bits.

        Addition works directly on two's complement (modulo 2**width); the
        bias transform used for comparisons is applied on the fly there.
        """

        return value & self._plane_mask

    def _encode_biased(self, value: int) -> int:
        """Bias-encoded scalar: signed order equals unsigned code order."""

        return (value + self._bias) & self._plane_mask

    def _decode(self, code: int) -> int:
        sign = 1 << (self.width - 1)
        return (code ^ sign) - sign

    def _effective_plane(self, block: int, b: int, lanes: int) -> int:
        """Plane word in biased space.

        Biased code = two's complement XOR sign_bit, so the sign plane is
        flipped (negative MSB 1 -> biased 0, positive MSB 0 -> biased 1);
        every other plane is unchanged.
        """

        word = self.planes[b][block] & lanes
        if b == self.width - 1:
            return (~word) & lanes
        return word

    # -- append -------------------------------------------------------------

    def append(self, values: Iterable[int | None]) -> OpStats:
        """Append a batch of rows (``None`` means NULL).

        All values are validated first so a bad batch never partially lands.
        """

        values = list(values)
        for v in values:
            if v is not None:
                self._valid(v)

        stats = OpStats()
        last_block = -1
        for v in values:
            block = self.row_count >> 6
            lane = self.row_count & 63
            if lane == 0:
                for plane in self.planes:
                    plane.append(0)
                self.null_words.append(0)
                self.block_min.append(None)
                self.block_max.append(None)
            bit = 1 << lane
            if v is None:
                self.null_words[block] |= bit
            else:
                code = self._encode(v)
                for b in range(self.width):
                    if (code >> b) & 1:
                        self.planes[b][block] |= bit
                if self.block_min[block] is None or v < self.block_min[block]:
                    self.block_min[block] = v
                if self.block_max[block] is None or v > self.block_max[block]:
                    self.block_max[block] = v
            self.row_count += 1
            last_block = block
        stats.touched_blocks = last_block + 1
        stats.written_blocks = last_block + 1
        stats.rows_updated = len(values)
        return stats

    # -- reads --------------------------------------------------------------

    def get(self, row: int) -> int | None:
        """Materialise one row (mainly for tests/verification)."""

        if not 0 <= row < self.row_count:
            raise IndexError("row out of range")
        block = row >> 6
        lane = row & 63
        if (self.null_words[block] >> lane) & 1:
            return None
        code = 0
        for b in range(self.width):
            if (self.planes[b][block] >> lane) & 1:
                code |= 1 << b
        return self._decode(code)

    def to_list(self) -> list[int | None]:
        return [self.get(i) for i in range(self.row_count)]

    def _block_lane_mask(self, block: int) -> int:
        """Mask of lanes that hold real rows in a (possibly partial) block."""

        start = block << 6
        live = min(WORD_BITS, self.row_count - start)
        return (1 << live) - 1

    # -- range selection ----------------------------------------------------

    def _compare_block(self, block: int, target: int, lanes: int) -> tuple[int, int]:
        """Unsigned lane-wise comparison against a scalar target.

        Returns ``(ge_mask, le_mask)`` restricted to ``lanes``.  Stored
        planes are viewed in biased space (sign plane flipped), where
        signed order equals unsigned order.  Scans planes MSB -> LSB while
        tracking which lanes are still equal and which are already greater.
        """

        target = self._encode_biased(target)
        # Both accumulators stay restricted to the live, non-null lanes so
        # dead lanes in a partial final block can never pollute the result.
        equal = lanes
        greater = 0
        for b in range(self.width - 1, -1, -1):
            abit = self._effective_plane(block, b, lanes)
            if (target >> b) & 1:
                # Among still-equal lanes only A=1 stays equal; A=0 loses.
                equal = equal & abit
            else:
                # Equal lanes with A=1 become greater; others stay equal.
                greater = greater | (equal & abit)
                equal = equal & (~abit) & lanes
        ge = greater | equal
        le = lanes & ~greater
        return ge & lanes, le & lanes

    def _range_term_mask(self, block: int, rng: "Range") -> int:
        """Lane mask of non-null rows in this block satisfying ``rng``."""

        if rng.column != self.name:
            raise ValueError(f"range references wrong column: {rng.column}")
        live = self._block_lane_mask(block)
        non_null = live & ~self.null_words[block]
        if non_null == 0:
            return 0
        # Sparse pruning from the block summary: no plane word is read.
        bmin, bmax = self.block_min[block], self.block_max[block]
        if bmin is None:
            return 0
        if rng.low is not None and bmax < rng.low:
            return 0
        if rng.high is not None and bmin > rng.high:
            return 0

        mask = non_null
        if rng.low is not None:
            ge, _ = self._compare_block(block, rng.low, non_null)
            mask &= ge
        if rng.high is not None:
            _, le = self._compare_block(block, rng.high, non_null)
            mask &= le
        return mask & non_null & self._block_lane_mask(block)

    def range_mask(self, block: int, rng: "Range") -> int:
        return self._range_term_mask(block, rng)

    # -- mutation -----------------------------------------------------------

    def add_constant_block(
        self, block: int, sel: int, delta: int
    ) -> tuple[int, int]:
        """Add signed ``delta`` to selected lanes of one block.

        Returns ``(updated_mask, overflow_mask)``.  Unselected and NULL
        lanes are left bit-for-bit untouched.  The addition is a bit-serial
        ripple carry running all 64 lanes in parallel.
        """

        if not self._min_val <= delta <= self._max_val:
            raise OverflowError(
                f"delta {delta} out of range for {self.width}-bit column"
            )
        sel &= self._block_lane_mask(block) & ~self.null_words[block]
        if sel == 0:
            return 0, 0

        dcode = self._encode(delta)
        carry = 0
        carry_in_sign = 0
        for b in range(self.width):
            x = self.planes[b][block]
            dword = MASK if ((dcode >> b) & 1) else 0
            sx = x & sel
            sd = dword & sel
            new_carry = (sx & sd) | (sx & carry) | (sd & carry)
            sum_bit = (x ^ dword ^ carry) & sel
            # Replace only selected lane bits; every other lane is preserved.
            self.planes[b][block] = (x & ~sel) | sum_bit
            # Carry *out* of the plane just below the sign plane is the
            # carry *into* the sign plane; capture it after the update.
            if b == self.width - 2:
                carry_in_sign = new_carry
            carry = new_carry
        carry_out_sign = carry
        # Signed overflow: carry into the sign plane != carry out of it.
        overflow = sel & (carry_in_sign ^ carry_out_sign)
        return sel, overflow & MASK

    def set_null(self, block: int, lane_mask: int) -> None:
        self.null_words[block] |= lane_mask & MASK

    # -- sums ---------------------------------------------------------------

    def sum_block(self, block: int, lane_mask: int) -> int:
        """Exact Python-int sum of non-null selected lanes in one block."""

        total = 0
        word = lane_mask & ~self.null_words[block] & self._block_lane_mask(block)
        while word:
            low = word & -word
            lane = low.bit_length() - 1
            code = 0
            for b in range(self.width):
                if (self.planes[b][block] >> lane) & 1:
                    code |= 1 << b
            total += self._decode(code)
            word ^= low
        return total


class BitPlaneTable:
    """Holds several :class:`BitPlaneColumn` instances sharing row identity."""

    def __init__(self, schema: Mapping[str, int] | Sequence[tuple[str, int]]):
        items = list(schema.items()) if isinstance(schema, Mapping) else list(schema)
        if not items:
            raise ValueError("table needs at least one column")
        names = [n for n, _ in items]
        if len(set(names)) != len(names):
            raise ValueError("duplicate column names")
        self.columns: dict[str, BitPlaneColumn] = {
            name: BitPlaneColumn(name, width) for name, width in items
        }
        self.column_order = names

    @property
    def row_count(self) -> int:
        return self.columns[self.column_order[0]].row_count

    def block_count(self) -> int:
        return self.columns[self.column_order[0]].block_count

    def append(self, rows: Iterable[Mapping[str, int | None] | Sequence]) -> OpStats:
        """Append a batch; rows may be dicts or tuples in column order."""

        rows = list(rows)
        batches: dict[str, list[int | None]] = {n: [] for n in self.column_order}
        for row in rows:
            if isinstance(row, Mapping):
                for name in self.column_order:
                    if name not in row:
                        raise KeyError(f"missing column value: {name}")
                    batches[name].append(row[name])
            else:
                seq = list(row)
                if len(seq) != len(self.column_order):
                    raise ValueError("tuple row width does not match schema")
                for name, v in zip(self.column_order, seq):
                    batches[name].append(v)
        # Validate the whole batch up front so no column is partially grown.
        for name in self.column_order:
            col = self.columns[name]
            for v in batches[name]:
                if v is not None:
                    col._valid(v)
        for name in self.column_order:
            self.columns[name].append(batches[name])
        stats = OpStats()
        stats.touched_blocks = self.block_count()
        stats.written_blocks = self.block_count()
        stats.rows_updated = len(rows)
        return stats

    # -- predicate evaluation ----------------------------------------------

    def selection(
        self, predicate: Predicate | None
    ) -> tuple[list[int], OpStats]:
        """Evaluate the predicate against the current snapshot.

        Returns one selection mask per block plus stats.  Overlapping terms
        are unioned/intersected as masks, so each row is selected at most
        once regardless of how many ranges cover it.  Blocks whose summary
        rules out every term are skipped and counted in ``skipped_blocks``.
        """

        predicate = predicate or Predicate()
        out: list[int] = []
        stats = OpStats()
        for block in range(self.block_count()):
            col0 = self.columns[self.column_order[0]]
            live = col0._block_lane_mask(block)
            if not predicate.terms:
                # Empty predicate: every live row.  Target-null rows are
                # masked out again by the adder, so they never change.
                out.append(live)
                stats.rows_selected += live.bit_count()
                stats.touched_blocks += 1
                continue

            term_masks: list[int] = []
            for term in predicate.terms:
                col = self.columns[term.column]
                bmin, bmax = col.block_min[block], col.block_max[block]
                pruned = bmin is None
                if not pruned:
                    if term.low is not None and bmax < term.low:
                        pruned = True
                    elif term.high is not None and bmin > term.high:
                        pruned = True
                if pruned:
                    term_masks.append(0)
                    continue
                stats.touched_blocks += 1
                term_masks.append(col._range_term_mask(block, term))

            if predicate.combinator == ALL:
                mask = live
                for tm in term_masks:
                    mask &= tm
            else:
                mask = 0
                for tm in term_masks:
                    mask |= tm
            mask &= live
            if mask == 0:
                stats.skipped_blocks += 1
            out.append(mask)
            stats.rows_selected += mask.bit_count()
        return out, stats

    # -- update -------------------------------------------------------------

    def update_add(
        self,
        target: str,
        delta: int,
        predicate: Predicate | None,
        overflow_policy: str = ROLLBACK,
    ) -> OpStats:
        """Add a signed constant to rows satisfying a compound predicate.

        The predicate is evaluated once against the snapshot at statement
        start; overlapping ranges therefore update each qualifying row only
        once.  ``overflow_policy`` is :data:`ROLLBACK` (the whole statement
        is undone and :class:`ArithmeticOverflowError` raised) or
        :data:`NULLIFY` (only overflowing rows become NULL).
        """

        if overflow_policy not in (ROLLBACK, NULLIFY):
            raise ValueError("overflow_policy must be ROLLBACK or NULLIFY")
        col = self.columns[target]

        # Phase 1: snapshot selection, before any mutation.
        masks, sel_stats = self.selection(predicate)
        stats = OpStats()
        stats.extra["selection"] = sel_stats
        stats.rows_selected = sel_stats.rows_selected

        # Phase 2: simulate the arithmetic block by block, keeping word
        # snapshots so a rollback restores the exact plane/null words.
        simulated = []  # (block, sel, overflow, plane_snapshot, null_snapshot)
        overflow_rows = 0
        for block, sel in enumerate(masks):
            if sel == 0:
                stats.skipped_blocks += 1
                continue
            stats.touched_blocks += 1
            plane_snapshot = [p[block] for p in col.planes]
            null_snapshot = col.null_words[block]
            _, ovf = col.add_constant_block(block, sel, delta)
            simulated.append((block, sel, ovf, plane_snapshot, null_snapshot))
            overflow_rows += ovf.bit_count()

        stats.written_blocks = len(simulated)

        if overflow_rows and overflow_policy == ROLLBACK:
            for block, _sel, _ovf, plane_snapshot, null_snapshot in simulated:
                for b in range(col.width):
                    col.planes[b][block] = plane_snapshot[b]
                col.null_words[block] = null_snapshot
            stats.rows_updated = 0
            stats.rows_nullified = 0
            raise ArithmeticOverflowError(
                f"signed overflow on {overflow_rows} row(s); statement rolled back"
            )

        # Phase 3: commit.  Under NULLIFY the overflowing rows become NULL;
        # their stale plane bits are never read again.  Rows whose target is
        # NULL were selected by another column's term but never change.
        nullified = 0
        updated = 0
        for block, sel, ovf, _ps, _ns in simulated:
            effective = sel & ~col.null_words[block]
            if ovf and overflow_policy == NULLIFY:
                col.set_null(block, ovf)
                nullified += ovf.bit_count()
            updated += (effective & ~ovf).bit_count()
        stats.rows_updated = updated
        stats.rows_nullified = nullified
        self._rebuild_summaries()
        return stats

    # -- group sums ---------------------------------------------------------

    def group_sum(
        self,
        value_column: str,
        group_column: str,
    ) -> tuple[dict[int, int | None], OpStats]:
        """Exact per-group sum.

        NULL values do not participate.  A group whose every value is NULL
        maps to ``None``.  Rows with a NULL group key are ignored, as in
        SQL.  Sums use Python arbitrary-precision integers, so they are
        exact regardless of column width.
        """

        val = self.columns[value_column]
        grp = self.columns[group_column]
        stats = OpStats()
        sums: dict[int, int] = {}
        counts: dict[int, int] = {}
        g_planes = grp.planes
        v_planes = val.planes
        g_width = grp.width
        v_width = val.width
        for block in range(self.block_count()):
            stats.touched_blocks += 1
            live = grp._block_lane_mask(block)
            keys_word = live & ~grp.null_words[block]
            v_null = val.null_words[block]
            while keys_word:
                low = keys_word & -keys_word
                lane = low.bit_length() - 1
                code = 0
                for b in range(g_width):
                    if (g_planes[b][block] >> lane) & 1:
                        code |= 1 << b
                key = grp._decode(code)
                if (v_null & low) == 0:
                    value_code = 0
                    for b in range(v_width):
                        if (v_planes[b][block] >> lane) & 1:
                            value_code |= 1 << b
                    sums[key] = sums.get(key, 0) + val._decode(value_code)
                    counts[key] = counts.get(key, 0) + 1
                else:
                    counts.setdefault(key, 0)
                keys_word ^= low
        result: dict[int, int | None] = {
            key: (sums[key] if cnt > 0 else None) for key, cnt in counts.items()
        }
        return result, stats

    # -- helpers ------------------------------------------------------------

    def _rebuild_summaries(self) -> None:
        """Recompute per-block min/max after a NULLIFY commit."""

        for col in self.columns.values():
            for block in range(col.block_count):
                col.block_min[block] = None
                col.block_max[block] = None
            for row in range(col.row_count):
                block = row >> 6
                v = col.get(row)
                if v is None:
                    continue
                if col.block_min[block] is None or v < col.block_min[block]:
                    col.block_min[block] = v
                if col.block_max[block] is None or v > col.block_max[block]:
                    col.block_max[block] = v
