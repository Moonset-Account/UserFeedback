"""Cache slice / set index arithmetic and per-page footprint computation.

The set index of a physical line address on a given slice is computed from the
address bits *above* the line-offset bits, XORed with the slice's bit masks::

    index = XOR over m in masks of ((addr >> line_bits) & m)

The index must fit in ``0 .. sets_per_slice - 1``; masks are validated against
that range.  This is the "address-bit XOR" family of hashing used by common
inclusive/non-inclusive LLC slice schemes; all of it is synthetic data, there is
no hardware dependency.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping


@dataclass(frozen=True)
class SliceFormula:
    """XOR-over-address-bit-masks formula for one LLC slice.

    Attributes:
        slice_id: Stable identifier of the slice (non-negative int).
        masks: Bit masks applied to the word ``addr >> line_bits`` before
            XOR-reduction.  At least one mask is required and every mask must
            be non-zero and smaller than ``sets_per_slice``.
    """

    slice_id: int
    masks: tuple[int, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.slice_id, int) or self.slice_id < 0:
            raise ValueError("slice_id must be a non-negative integer")
        if not self.masks:
            raise ValueError(f"slice {self.slice_id}: at least one mask is required")
        if any(not isinstance(m, int) or m <= 0 for m in self.masks):
            raise ValueError(f"slice {self.slice_id}: masks must be positive integers")

    def index_of(self, line_word: int, index_bits: int) -> int:
        """Return the set index for ``line_word = addr >> line_bits``."""
        index = 0
        for mask in self.masks:
            index ^= line_word & mask
        if index >= (1 << index_bits):
            raise ValueError(
                f"slice {self.slice_id}: computed index {index} does not fit in "
                f"{index_bits} bits (mask set inconsistent with sets_per_slice)"
            )
        return index


@dataclass(frozen=True)
class Footprint:
    """Every ``(slice_id, set_id)`` pair touched by one page/frame.

    ``by_slice`` maps a slice id to the *sorted* tuple of distinct set ids that
    the frame reaches on that slice.  A page touches every slice, so the mapping
    contains one entry per topology slice.
    """

    by_slice: Mapping[int, tuple[int, ...]]

    def pairs(self) -> frozenset[tuple[int, int]]:
        """Flatten the footprint into an immutable set of (slice, set) pairs."""
        out: set[tuple[int, int]] = set()
        for slice_id, sets in self.by_slice.items():
            for set_id in sets:
                out.add((slice_id, set_id))
        return frozenset(out)

    def to_dict(self) -> dict[str, list[int]]:
        return {str(slice_id): list(sets) for slice_id, sets in self.by_slice.items()}


class CacheTopology:
    """Synthetic LLC topology: line size, slice formulas and set geometry.

    Args:
        line_size: Cache line size in bytes; must be a positive power of two.
        sets_per_slice: Number of sets per slice; must be a positive power of
            two (the XOR hash produces plain bit-width indices).
        slices: Slice formulas, one per LLC slice.  Slice ids must be unique.
    """

    def __init__(
        self,
        line_size: int,
        sets_per_slice: int,
        slices: Iterable[SliceFormula],
    ) -> None:
        if not isinstance(line_size, int) or line_size <= 0 or (line_size & (line_size - 1)):
            raise ValueError("line_size must be a positive power of two")
        if not isinstance(sets_per_slice, int) or sets_per_slice <= 0:
            raise ValueError("sets_per_slice must be a positive power of two")
        if sets_per_slice & (sets_per_slice - 1):
            raise ValueError("sets_per_slice must be a positive power of two")
        slice_list = tuple(slices)
        if not slice_list:
            raise ValueError("at least one slice formula is required")
        ids = [s.slice_id for s in slice_list]
        if len(set(ids)) != len(ids):
            raise ValueError("slice ids must be unique")
        index_mask = sets_per_slice - 1
        for formula in slice_list:
            bad = [m for m in formula.masks if m > index_mask]
            if bad:
                raise ValueError(
                    f"slice {formula.slice_id}: mask(s) {bad} exceed index mask "
                    f"{index_mask} ({sets_per_slice} sets per slice)"
                )
        self.line_size = line_size
        self.line_bits = line_size.bit_length() - 1
        self.sets_per_slice = sets_per_slice
        self.index_bits = sets_per_slice.bit_length() - 1
        self.slices: tuple[SliceFormula, ...] = slice_list

    # ------------------------------------------------------------------
    def set_index(self, address: int, slice_id: int) -> int:
        """Compute the set index of one physical address on one slice."""
        if address < 0:
            raise ValueError("address must be non-negative")
        formula = self._formula(slice_id)
        return formula.index_of(address >> self.line_bits, self.index_bits)

    def head_sets(self, base: int) -> dict[int, int]:
        """Set selected by the first line of a page on every slice.

        This is the page "head colour": necessary information, but never
        sufficient by itself -- call :meth:`footprint` for the full judgement.
        """
        return {
            formula.slice_id: formula.index_of(base >> self.line_bits, self.index_bits)
            for formula in self.slices
        }

    def footprint(self, base: int, size: int) -> Footprint:
        """Return every (slice, set) pair a frame ``[base, base+size)`` reaches.

        The whole frame is scanned line by line on every slice; two frames with
        the same head colour can diverge here, and frames whose head colours
        differ can still collide here, which is why placement must use this
        full footprint rather than the head colour.
        """
        if base < 0 or size <= 0:
            raise ValueError("base must be >= 0 and size must be > 0")
        if base % self.line_size or size % self.line_size:
            raise ValueError("base and size must be multiples of the line size")
        line_count = size // self.line_size
        by_slice: dict[int, list[int]] = {
            formula.slice_id: set() for formula in self.slices  # type: ignore[dict-item]
        }
        for offset in range(line_count):
            line_word = (base + offset * self.line_size) >> self.line_bits
            for formula in self.slices:
                by_slice[formula.slice_id].add(  # type: ignore[union-attr]
                    formula.index_of(line_word, self.index_bits)
                )
        return Footprint(
            by_slice={
                slice_id: tuple(sorted(sets))  # type: ignore[arg-type]
                for slice_id, sets in by_slice.items()
            }
        )

    def witness_lines(
        self,
        base_a: int,
        size_a: int,
        base_b: int,
        size_b: int,
    ) -> tuple[WitnessLine, ...]:
        """Concrete colliding physical lines for two overlapping footprints.

        Returns one :class:`WitnessLine` per shared ``(slice, set)`` pair.  Each
        witness carries the lowest aligned line address in *each* frame that
        maps to that pair, so the collision is directly re-checkable via
        :meth:`set_index`.
        """
        fp_a = self.footprint(base_a, size_a).pairs()
        fp_b = self.footprint(base_b, size_b).pairs()
        shared = sorted(fp_a & fp_b)
        out: list[WitnessLine] = []
        for slice_id, set_id in shared:
            line_a = self._first_line_for(base_a, size_a, slice_id, set_id)
            line_b = self._first_line_for(base_b, size_b, slice_id, set_id)
            out.append(
                WitnessLine(
                    slice_id=slice_id,
                    set_id=set_id,
                    address_a=line_a,
                    address_b=line_b,
                )
            )
        return tuple(out)

    # ------------------------------------------------------------------
    def _formula(self, slice_id: int) -> SliceFormula:
        for formula in self.slices:
            if formula.slice_id == slice_id:
                return formula
        raise KeyError(f"unknown slice_id {slice_id}")

    def _first_line_for(
        self, base: int, size: int, slice_id: int, set_id: int
    ) -> int:
        formula = self._formula(slice_id)
        line_count = size // self.line_size
        for offset in range(line_count):
            address = base + offset * self.line_size
            if formula.index_of(address >> self.line_bits, self.index_bits) == set_id:
                return address
        raise RuntimeError("internal error: promised collision not found")


@dataclass(frozen=True)
class WitnessLine:
    """One concrete LLC collision: two physical lines mapping to one (slice,set)."""

    slice_id: int
    set_id: int
    address_a: int
    address_b: int

    def to_dict(self) -> dict[str, int]:
        return {
            "slice_id": self.slice_id,
            "set_id": self.set_id,
            "address_a": self.address_a,
            "address_b": self.address_b,
        }
