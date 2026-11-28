"""Choose a minimum set of opaque patches for a jointly translated copy mask.

Model
-----
Coordinates are integers.  Every rectangle is half open::

    [x0, x1) x [y0, y1)

``(x0, y0)`` is the lower-left cell and ``(x1, y1)`` is one past the
upper-right cell.  Edge-adjacent rectangles such as ``[0, 2)`` and ``[2, 4)``
share no cell, but their union covers ``[0, 4)``, so they may jointly cover an
area.

All selected patches move together.  A displacement ``(dx, dy)`` is allowed
exactly when ``dx_min <= dx <= dx_max`` and ``dy_min <= dy <= dy_max``; every
combination of the two ranges must work.

A patch cell ``q`` covers ``q + (dx, dy)`` at shift ``(dx, dy)``.  A sensitive
cell ``s`` is covered at that shift iff ``s - (dx, dy)`` is a patch cell, which
means "``s`` is covered at every allowed shift" iff the whole expanded region::

    S - D = [x0 - dx_max, x1 - dx_min) x [y0 - dy_max, y1 - dy_min)

is contained in the union of the selected patches.  Likewise a patch can
illegally cover a marker cell at some shift iff it intersects the expanded
marker region ``M - D``; such a patch is never usable.  The task therefore
reduces to an exact, static set-cover problem over rectangles, which this
module solves by exhaustive subset enumeration (at most ``MAX_PATCHES``
candidates).

Public API
----------
``select_patches(sensitive, markers, patches, dx_range, dy_range)``
    Convenience entry point.
``solve(problem)``
    Exact solver; returns a :class:`Solution`.
``evaluate_subset(problem, patch_ids)``
    Independent verifier for an arbitrary candidate subset.
``Rect``, ``Patch``, ``Problem``, ``Solution``
    Data containers.

Run ``python3 mask_selector.py --input problem.json`` for the JSON CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "MAX_PATCHES",
    "MAX_WITNESS_CELLS",
    "Patch",
    "Problem",
    "Rect",
    "Solution",
    "evaluate_subset",
    "select_patches",
    "solve",
]

MAX_PATCHES = 16
MAX_WITNESS_CELLS = 10_000

PatchId = int | str
Cell = tuple[int, int]
RectTuple = tuple[int, int, int, int]


# ---------------------------------------------------------------------------
# validation helpers
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_int(value: Any, name: str) -> int:
    if not _is_int(value):
        raise TypeError(f"{name} must be an integer, got {value!r}")
    return value


def _check_id(value: Any) -> PatchId:
    if _is_int(value):
        return value
    if isinstance(value, str) and value:
        return value
    raise TypeError("patch id must be a non-empty string or an integer")


def _is_sequence(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Rect:
    """A non-empty half-open integer rectangle ``[x0, x1) x [y0, y1)``."""

    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        for name in ("x0", "y0", "x1", "y1"):
            _check_int(getattr(self, name), f"Rect.{name}")
        if self.x0 >= self.x1:
            raise ValueError("Rect requires x0 < x1")
        if self.y0 >= self.y1:
            raise ValueError("Rect requires y0 < y1")

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    @property
    def area(self) -> int:
        return self.width * self.height

    def as_tuple(self) -> RectTuple:
        return (self.x0, self.y0, self.x1, self.y1)

    def translated(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy)

    def contains_cell(self, x: int, y: int) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    def contains_rect(self, other: "Rect") -> bool:
        return (
            self.x0 <= other.x0
            and self.y0 <= other.y0
            and other.x1 <= self.x1
            and other.y1 <= self.y1
        )

    def intersects(self, other: "Rect") -> bool:
        """True when the rectangles share at least one cell (positive area)."""
        return (
            self.x0 < other.x1
            and other.x0 < self.x1
            and self.y0 < other.y1
            and other.y0 < self.y1
        )

    def intersection(self, other: "Rect") -> "Rect | None":
        if not self.intersects(other):
            return None
        return Rect(
            max(self.x0, other.x0),
            max(self.y0, other.y0),
            min(self.x1, other.x1),
            min(self.y1, other.y1),
        )

    def cells(self) -> Iterable[Cell]:
        for y in range(self.y0, self.y1):
            for x in range(self.x0, self.x1):
                yield (x, y)


def _as_rect(value: Any, name: str = "rectangle") -> Rect:
    if isinstance(value, Rect):
        return value
    if _is_sequence(value) and len(value) == 4:
        return Rect(value[0], value[1], value[2], value[3])
    raise TypeError(
        f"{name} must be Rect or a 4-item (x0, y0, x1, y1) sequence, got {value!r}"
    )


@dataclass(frozen=True)
class Patch:
    """A candidate opaque patch with a unique id."""

    patch_id: PatchId
    rect: Rect

    def __post_init__(self) -> None:
        object.__setattr__(self, "patch_id", _check_id(self.patch_id))
        object.__setattr__(self, "rect", _as_rect(self.rect, "Patch.rect"))


def _as_patch(value: Any) -> Patch:
    if isinstance(value, Patch):
        return value
    if _is_sequence(value) and len(value) == 2:
        return Patch(value[0], _as_rect(value[1], "patch rectangle"))
    if isinstance(value, dict) and "id" in value and "rect" in value:
        return Patch(value["id"], _as_rect(value["rect"], "patch rectangle"))
    raise TypeError(
        f"patch must be Patch, (id, rect), or {{'id','rect'}}, got {value!r}"
    )


def _as_range(value: Any, name: str) -> tuple[int, int]:
    if _is_int(value):
        return (value, value)
    if not _is_sequence(value) or len(value) != 2:
        raise TypeError(
            f"{name} must be an int or a 2-item (min, max) sequence, got {value!r}"
        )
    lo = _check_int(value[0], f"{name}[0]")
    hi = _check_int(value[1], f"{name}[1]")
    if lo > hi:
        raise ValueError(f"{name} requires min <= max")
    return (lo, hi)


# ---------------------------------------------------------------------------
# problem / solution containers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    """A complete mask-selection instance.

    ``dx_range``/``dy_range`` are inclusive integer displacement ranges; every
    combination in the Cartesian product is required to work.
    """

    sensitive: Sequence[Rect]
    markers: Sequence[Rect] = ()
    patches: Sequence[Patch] = ()
    dx_range: tuple[int, int] | int = (0, 0)
    dy_range: tuple[int, int] | int = (0, 0)

    def __post_init__(self) -> None:
        sensitive = tuple(_as_rect(r, "sensitive rectangle") for r in self.sensitive)
        markers = tuple(_as_rect(r, "marker rectangle") for r in self.markers)
        patches = tuple(_as_patch(p) for p in self.patches)
        dx_range = _as_range(self.dx_range, "dx_range")
        dy_range = _as_range(self.dy_range, "dy_range")

        if len(patches) > MAX_PATCHES:
            raise ValueError(
                f"at most {MAX_PATCHES} candidate patches are supported, "
                f"got {len(patches)}"
            )
        ids = [p.patch_id for p in patches]
        if len(set(ids)) != len(ids):
            raise ValueError("patch ids must be unique")
        if ids and not (
            all(_is_int(i) for i in ids) or all(isinstance(i, str) for i in ids)
        ):
            raise TypeError("patch ids must be all integers or all strings")

        object.__setattr__(self, "sensitive", sensitive)
        object.__setattr__(self, "markers", markers)
        object.__setattr__(self, "patches", patches)
        object.__setattr__(self, "dx_range", dx_range)
        object.__setattr__(self, "dy_range", dy_range)


@dataclass(frozen=True)
class Solution:
    """Result of :func:`solve`.

    A feasible result fills ``selected`` and ``count``.  An infeasible result
    leaves ``selected`` empty and reports a deterministic best-effort
    ``candidate`` plus a concrete allowed ``witness_shift`` and the exact
    sensitive cells exposed at that shift.  ``witness_exposed_cells`` is capped
    at ``MAX_WITNESS_CELLS``; ``witness_exposed_count`` and
    ``witness_exposed_regions`` are always exact, so the claim can be checked
    independently.
    """

    feasible: bool
    selected: tuple[PatchId, ...]
    count: int
    candidate: tuple[PatchId, ...] = ()
    witness_shift: tuple[int, int] | None = None
    witness_exposed_cells: tuple[Cell, ...] = ()
    witness_exposed_count: int = 0
    witness_exposed_regions: tuple[Rect, ...] = ()
    witness_exposed_truncated: bool = False
    witness_marker_cells: tuple[Cell, ...] = ()
    witness_marker_count: int = 0
    witness_marker_regions: tuple[Rect, ...] = ()
    excluded_patches: tuple[PatchId, ...] = ()
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        """JSON-friendly mapping of the whole result."""
        witness = None
        if self.witness_shift is not None:
            witness = {
                "shift": list(self.witness_shift),
                "exposed_cells": [list(c) for c in self.witness_exposed_cells],
                "exposed_count": self.witness_exposed_count,
                "exposed_regions": [r.as_tuple() for r in self.witness_exposed_regions],
                "exposed_truncated": self.witness_exposed_truncated,
                "marker_cells": [list(c) for c in self.witness_marker_cells],
                "marker_count": self.witness_marker_count,
                "marker_regions": [r.as_tuple() for r in self.witness_marker_regions],
            }
        return {
            "feasible": self.feasible,
            "selected": list(self.selected),
            "count": self.count,
            "candidate": list(self.candidate),
            "witness": witness,
            "excluded_patches": list(self.excluded_patches),
            "reason": self.reason,
        }


# ---------------------------------------------------------------------------
# rectangle algebra
# ---------------------------------------------------------------------------


def _expanded(rect: Rect, dx_range: tuple[int, int], dy_range: tuple[int, int]) -> Rect:
    """Return ``rect - D`` where ``D`` is the inclusive displacement box."""
    dx_min, dx_max = dx_range
    dy_min, dy_max = dy_range
    return Rect(
        rect.x0 - dx_max,
        rect.y0 - dy_max,
        rect.x1 - dx_min,
        rect.y1 - dy_min,
    )


def _subtract_one(rect: Rect, cutter: Rect) -> list[Rect]:
    """Return ``rect \\ cutter`` as up to four disjoint rectangles."""
    if not rect.intersects(cutter):
        return [rect]

    pieces: list[Rect] = []

    def add(x0: int, y0: int, x1: int, y1: int) -> None:
        if x0 < x1 and y0 < y1:
            pieces.append(Rect(x0, y0, x1, y1))

    if rect.y0 < cutter.y0:  # full-width band below the cutter
        add(rect.x0, rect.y0, rect.x1, min(rect.y1, cutter.y0))
    if cutter.y1 < rect.y1:  # full-width band above the cutter
        add(rect.x0, max(rect.y0, cutter.y1), rect.x1, rect.y1)

    mid_y0 = max(rect.y0, cutter.y0)
    mid_y1 = min(rect.y1, cutter.y1)
    if rect.x0 < cutter.x0:  # left slab beside the cutter
        add(rect.x0, mid_y0, min(rect.x1, cutter.x0), mid_y1)
    if cutter.x1 < rect.x1:  # right slab beside the cutter
        add(max(rect.x0, cutter.x1), mid_y0, rect.x1, mid_y1)

    return pieces


def _subtract_many(rects: Iterable[Rect], cutters: Iterable[Rect]) -> list[Rect]:
    """Return ``rects \\ cutters`` as a list of rectangles."""
    remaining = list(rects)
    for cutter in cutters:
        if not remaining:
            break
        next_remaining: list[Rect] = []
        for rect in remaining:
            next_remaining.extend(_subtract_one(rect, cutter))
        remaining = next_remaining
    return remaining


def _sort_regions(regions: Iterable[Rect]) -> tuple[Rect, ...]:
    return tuple(sorted(regions, key=lambda r: (r.y0, r.x0, r.y1, r.x1)))


def _disjoint_pieces(rects: Sequence[Rect]) -> list[tuple[Rect, int]]:
    """Decompose the union of ``rects`` into pairwise disjoint rectangles.

    Overlapping sensitive rectangles are a normal input; normalizing them once
    keeps exposed-region reporting and atom weights free of double counting.
    Each piece is tagged with the index of one original rectangle that fully
    contains it, which supplies a valid witness later.
    """
    if not rects:
        return []
    xs = sorted({r.x0 for r in rects} | {r.x1 for r in rects})
    ys = sorted({r.y0 for r in rects} | {r.y1 for r in rects})

    pieces: list[tuple[Rect, int]] = []
    for xi in range(len(xs) - 1):
        x0, x1 = xs[xi], xs[xi + 1]
        run: tuple[int, int, int] | None = None  # y0, y1, source
        for yi in range(len(ys) - 1):
            y0, y1 = ys[yi], ys[yi + 1]
            source = None
            for index, rect in enumerate(rects):
                if rect.contains_rect(Rect(x0, y0, x1, y1)):
                    source = index
                    break
            if source is None:
                if run is not None:
                    pieces.append((Rect(x0, run[0], x1, run[1]), run[2]))
                    run = None
                continue
            if run is not None and run[1] == y0 and run[2] == source:
                run = (run[0], y1, source)
            else:
                if run is not None:
                    pieces.append((Rect(x0, run[0], x1, run[1]), run[2]))
                run = (y0, y1, source)
        if run is not None:
            pieces.append((Rect(x0, run[0], x1, run[1]), run[2]))
    return pieces


def _union_area(regions: Sequence[Rect]) -> int:
    """Exact number of distinct cells covered by ``regions``."""
    if not regions:
        return 0
    xs = sorted({r.x0 for r in regions} | {r.x1 for r in regions})
    ys = sorted({r.y0 for r in regions} | {r.y1 for r in regions})
    total = 0
    for yi in range(len(ys) - 1):
        for xi in range(len(xs) - 1):
            probe = Rect(xs[xi], ys[yi], xs[xi + 1], ys[yi + 1])
            if any(probe.intersects(r) for r in regions):
                total += probe.area
    return total


def _materialize_cells(
    regions: Sequence[Rect], cap: int
) -> tuple[tuple[Cell, ...], int, bool]:
    """List distinct cells in row-major order, stopping after ``cap``."""
    total = _union_area(regions)
    seen: set[Cell] = set()
    cells: list[Cell] = []
    for region in regions:
        for cell in region.cells():
            if cell in seen:
                continue
            seen.add(cell)
            cells.append(cell)
            if len(cells) >= cap:
                cells.sort()
                return tuple(cells), total, total > len(cells)
    cells.sort()
    return tuple(cells), total, False


# ---------------------------------------------------------------------------
# exact set cover over atom signatures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Atom:
    rect: Rect
    source: int  # index into Problem.sensitive
    signature: int  # bit j set iff patch j covers the atom at every shift


def _atomize(
    regions: Sequence[tuple[Rect, int]], patch_rects: Sequence[Rect]
) -> list[_Atom]:
    """Split regions into atomic rectangles.

    ``regions`` holds ``(rect, source)`` pairs that are pairwise disjoint, so
    no atom is counted twice.  Every atom boundary is a region or patch
    boundary, hence each patch contains an atom entirely or not at all; its
    signature records exactly the patches that cover it at every shift.
    """
    atoms: list[_Atom] = []
    for region, source_index in regions:
        xs = {region.x0, region.x1}
        ys = {region.y0, region.y1}
        for patch in patch_rects:
            if region.x0 < patch.x0 < region.x1:
                xs.add(patch.x0)
            if region.x0 < patch.x1 < region.x1:
                xs.add(patch.x1)
            if region.y0 < patch.y0 < region.y1:
                ys.add(patch.y0)
            if region.y0 < patch.y1 < region.y1:
                ys.add(patch.y1)

        xs_sorted = sorted(xs)
        ys_sorted = sorted(ys)
        for yi in range(len(ys_sorted) - 1):
            for xi in range(len(xs_sorted) - 1):
                atom = Rect(
                    xs_sorted[xi],
                    ys_sorted[yi],
                    xs_sorted[xi + 1],
                    ys_sorted[yi + 1],
                )
                signature = 0
                for patch_index, patch in enumerate(patch_rects):
                    if patch.intersects(atom):
                        signature |= 1 << patch_index
                atoms.append(_Atom(atom, source_index, signature))
    return atoms


def _group_atoms(
    atoms: Sequence[_Atom],
    patch_count: int,
) -> tuple[list[int], list[_Atom], list[int], list[int]]:
    """Collapse atoms with equal signatures.

    Returns ``(signatures, representatives, patch_masks, weights)``.
    Constraint ``k`` requires a selected patch from ``signatures[k]``;
    ``patch_masks[j]`` is the bit set of constraints satisfied by patch ``j``.
    ``representatives[k]`` is one concrete atom of constraint ``k`` (used to
    build the infeasibility witness) and ``weights[k]`` is the total sensitive
    area behind it.
    """
    signatures: list[int] = []
    representatives: list[_Atom] = []
    weights: list[int] = []
    index_of: dict[int, int] = {}
    for atom in atoms:
        index = index_of.get(atom.signature)
        if index is None:
            index = len(signatures)
            index_of[atom.signature] = index
            signatures.append(atom.signature)
            representatives.append(atom)
            weights.append(atom.rect.area)
        else:
            weights[index] += atom.rect.area

    patch_masks = [0] * patch_count
    for constraint_index, signature in enumerate(signatures):
        bit = 1 << constraint_index
        for patch_index in range(patch_count):
            if signature & (1 << patch_index):
                patch_masks[patch_index] |= bit
    return signatures, representatives, patch_masks, weights


def _enumerate_subsets(
    patch_ids: Sequence[PatchId],
    patch_masks: Sequence[int],
    constraint_count: int,
    weights: Sequence[int],
) -> tuple[
    tuple[tuple[int, ...], int] | None,
    tuple[tuple[int, ...], int],
]:
    """Enumerate every subset once and pick the winners.

    Returns ``(best_feasible, best_candidate)`` as
    ``(chosen_indices, union_of_constraints)``.  Feasible subsets are ranked by
    ``(count, id_tuple)``; best-effort candidates by ``(weighted covered area
    descending, count ascending, id_tuple)``.  ``patch_ids`` must be sorted.
    """
    full_mask = (1 << constraint_count) - 1
    patch_count = len(patch_masks)

    best_feasible: tuple[tuple[int, ...], int] | None = None
    best_feasible_key: tuple[Any, ...] | None = None
    best_candidate: tuple[tuple[int, ...], int] = ((), 0)
    best_candidate_key: tuple[Any, ...] | None = None

    chosen: list[int] = []

    def evaluate(union: int, covered: int) -> None:
        nonlocal best_feasible, best_feasible_key
        nonlocal best_candidate, best_candidate_key
        ids = tuple(patch_ids[i] for i in chosen)
        count = len(chosen)
        if union == full_mask:
            key = (count, ids)
            if best_feasible_key is None or key < best_feasible_key:
                best_feasible_key = key
                best_feasible = (tuple(chosen), union)
        else:
            key = (-covered, count, ids)
            if best_candidate_key is None or key < best_candidate_key:
                best_candidate_key = key
                best_candidate = (tuple(chosen), union)

    def visit(index: int, union: int, covered: int) -> None:
        if index == patch_count:
            evaluate(union, covered)
            return
        visit(index + 1, union, covered)  # exclude this patch
        mask = patch_masks[index]
        new_bits = mask & ~union
        added = 0
        while new_bits:
            low = new_bits & -new_bits
            added += weights[low.bit_length() - 1]
            new_bits ^= low
        chosen.append(index)
        visit(index + 1, union | mask, covered + added)  # include it
        chosen.pop()

    visit(0, 0, 0)
    return best_feasible, best_candidate


# ---------------------------------------------------------------------------
# solving
# ---------------------------------------------------------------------------


def _marker_hits(
    markers: Sequence[Rect], shifted_patches: Sequence[Rect]
) -> list[Rect]:
    """Marker regions covered by at least one shifted patch."""
    hits: list[Rect] = []
    for marker in markers:
        for patch in shifted_patches:
            inter = marker.intersection(patch)
            if inter is not None:
                hits.append(inter)
    return hits


def _witness_shift(
    qx: int,
    qy: int,
    original: Rect,
    dx_range: tuple[int, int],
    dy_range: tuple[int, int],
) -> tuple[int, int]:
    """Pick an allowed shift ``d`` with ``(qx, qy) + d`` inside ``original``.

    ``(qx, qy)`` lies in ``original - D``, so at least one such shift exists.
    """
    dx_min, dx_max = dx_range
    dy_min, dy_max = dy_range
    dx = min(max(original.x0 - qx, dx_min), dx_max)
    dy = min(max(original.y0 - qy, dy_min), dy_max)
    if not original.contains_cell(qx + dx, qy + dy):
        raise AssertionError("internal error: witness shift leaves the region")
    return (dx, dy)


def solve(problem: Problem) -> Solution:
    """Solve ``problem`` exactly: fewest patches, ties broken by id."""
    if not isinstance(problem, Problem):
        raise TypeError("problem must be a Problem instance")

    dx_range = problem.dx_range
    dy_range = problem.dy_range
    # Sensitive rectangles may overlap; work on their disjoint decomposition so
    # every sensitive cell is counted and reported exactly once.
    sensitive_pieces = _disjoint_pieces(problem.sensitive)
    expanded_sensitive = [
        (_expanded(rect, dx_range, dy_range), source)
        for rect, source in sensitive_pieces
    ]
    expanded_markers = [_expanded(r, dx_range, dy_range) for r in problem.markers]

    ordered_patches = sorted(problem.patches, key=lambda p: p.patch_id)
    usable: list[Patch] = []
    excluded: list[PatchId] = []
    for patch in ordered_patches:
        if any(patch.rect.intersects(marker) for marker in expanded_markers):
            excluded.append(patch.patch_id)
        else:
            usable.append(patch)

    if not expanded_sensitive:
        return Solution(
            feasible=True,
            selected=(),
            count=0,
            excluded_patches=tuple(excluded),
            reason="no sensitive cells to cover",
        )

    atoms = _atomize(expanded_sensitive, [p.rect for p in usable])
    if not atoms:
        raise AssertionError("internal error: non-empty regions produced no atoms")
    signatures, representatives, patch_masks, weights = _group_atoms(
        atoms, len(usable)
    )

    best_feasible, best_candidate = _enumerate_subsets(
        [p.patch_id for p in usable], patch_masks, len(signatures), weights
    )

    if best_feasible is not None:
        chosen_indices, _ = best_feasible
        selected = tuple(usable[i].patch_id for i in chosen_indices)
        return Solution(
            feasible=True,
            selected=selected,
            count=len(selected),
            excluded_patches=tuple(excluded),
            reason="minimum marker-safe cover found",
        )

    # Infeasible: report the best marker-safe candidate, one concrete allowed
    # shift, and every sensitive cell left exposed at that shift.
    candidate_indices, candidate_union = best_candidate
    candidate_patches = tuple(usable[i] for i in candidate_indices)
    candidate_ids = tuple(p.patch_id for p in candidate_patches)

    missing = ((1 << len(signatures)) - 1) & ~candidate_union
    if missing == 0:
        raise AssertionError("internal error: complete cover was not marked feasible")
    lowest_missing = (missing & -missing).bit_length() - 1
    atom = representatives[lowest_missing]
    original = problem.sensitive[atom.source]
    shift = _witness_shift(atom.rect.x0, atom.rect.y0, original, dx_range, dy_range)
    dx, dy = shift

    shifted_patches = [p.rect.translated(dx, dy) for p in candidate_patches]

    exposed: list[Rect] = []
    for piece, _source in sensitive_pieces:
        exposed.extend(_subtract_many([piece], shifted_patches))
    exposed_regions = _sort_regions(exposed)
    exposed_cells, exposed_count, truncated = _materialize_cells(
        exposed_regions, MAX_WITNESS_CELLS
    )

    disjoint_markers = _disjoint_pieces(problem.markers)
    marker_rects = [rect for rect, _source in disjoint_markers]
    hit_regions = _sort_regions(_marker_hits(marker_rects, shifted_patches))
    marker_cells, marker_count, _ = _materialize_cells(
        hit_regions, MAX_WITNESS_CELLS
    )

    # The witness cell really is exposed: its pre-shift cell lies in this atom,
    # which no candidate patch contains, so no candidate patch covers it.
    witness_cell = (atom.rect.x0 + dx, atom.rect.y0 + dy)
    if not truncated and witness_cell not in set(exposed_cells):
        raise AssertionError("internal error: witness cell is not reported as exposed")

    if not problem.patches:
        reason = "infeasible: no candidate patches were supplied"
    elif not usable:
        reason = (
            "infeasible: every candidate patch intersects an expanded marker "
            "region, so none can ever be used"
        )
    else:
        reason = (
            "infeasible: no marker-safe selection of patches covers every "
            "expanded sensitive region"
        )

    return Solution(
        feasible=False,
        selected=(),
        count=0,
        candidate=candidate_ids,
        witness_shift=shift,
        witness_exposed_cells=exposed_cells,
        witness_exposed_count=exposed_count,
        witness_exposed_regions=exposed_regions,
        witness_exposed_truncated=truncated,
        witness_marker_cells=marker_cells,
        witness_marker_count=marker_count,
        witness_marker_regions=hit_regions,
        excluded_patches=tuple(excluded),
        reason=reason,
    )


def select_patches(
    sensitive: Sequence[Rect],
    markers: Sequence[Rect] = (),
    patches: Sequence[Patch] = (),
    dx_range: tuple[int, int] | int = (0, 0),
    dy_range: tuple[int, int] | int = (0, 0),
) -> Solution:
    """Convenience wrapper around :class:`Problem` and :func:`solve`."""
    return solve(
        Problem(
            sensitive=sensitive,
            markers=markers,
            patches=patches,
            dx_range=dx_range,
            dy_range=dy_range,
        )
    )


# ---------------------------------------------------------------------------
# independent checker
# ---------------------------------------------------------------------------


def evaluate_subset(problem: Problem, patch_ids: Sequence[PatchId]) -> dict[str, Any]:
    """Check an arbitrary subset against every allowed displacement.

    This is an independent verifier, not an optimizer.  It scans shifts in
    ``(dy, dx)`` lexicographic order and stops at the first shift where a
    sensitive cell is left exposed or a marker cell is covered.  ``valid`` is
    True only if no such shift exists.
    """
    if not isinstance(problem, Problem):
        raise TypeError("problem must be a Problem instance")
    by_id = {p.patch_id: p for p in problem.patches}
    ordered_ids: list[PatchId] = []
    for patch_id in patch_ids:
        if patch_id not in by_id:
            raise KeyError(f"unknown patch id {patch_id!r}")
        if patch_id in ordered_ids:
            raise ValueError(f"duplicate patch id {patch_id!r}")
        ordered_ids.append(patch_id)
    selected = [by_id[i] for i in ordered_ids]

    sensitive_pieces = [rect for rect, _src in _disjoint_pieces(problem.sensitive)]
    marker_pieces = [rect for rect, _src in _disjoint_pieces(problem.markers)]
    dx_min, dx_max = problem.dx_range
    dy_min, dy_max = problem.dy_range
    first_violation: dict[str, Any] | None = None
    checked = 0

    for dy in range(dy_min, dy_max + 1):
        for dx in range(dx_min, dx_max + 1):
            checked += 1
            shifted = [p.rect.translated(dx, dy) for p in selected]

            exposed: list[Rect] = []
            for sensitive in sensitive_pieces:
                exposed.extend(_subtract_many([sensitive], shifted))
            exposed_regions = _sort_regions(exposed)
            hits = _sort_regions(_marker_hits(marker_pieces, shifted))

            if exposed_regions or hits:
                exposed_cells, exposed_count, truncated = _materialize_cells(
                    exposed_regions, MAX_WITNESS_CELLS
                )
                marker_cells, marker_count, _ = _materialize_cells(
                    hits, MAX_WITNESS_CELLS
                )
                first_violation = {
                    "shift": (dx, dy),
                    "exposed_cells": exposed_cells,
                    "exposed_count": exposed_count,
                    "exposed_regions": exposed_regions,
                    "exposed_truncated": truncated,
                    "marker_cells": marker_cells,
                    "marker_count": marker_count,
                    "marker_regions": hits,
                }
                break
        if first_violation is not None:
            break

    return {
        "valid": first_violation is None,
        "selected": tuple(ordered_ids),
        "shifts_checked": checked,
        "first_violation": first_violation,
    }


# ---------------------------------------------------------------------------
# JSON command line interface
# ---------------------------------------------------------------------------


def _problem_from_json(data: Any) -> Problem:
    if not isinstance(data, dict):
        raise TypeError("input JSON must be an object")
    return Problem(
        sensitive=[
            _as_rect(r, "sensitive rectangle") for r in data.get("sensitive", [])
        ],
        markers=[_as_rect(r, "marker rectangle") for r in data.get("markers", [])],
        patches=[_as_patch(p) for p in data.get("patches", [])],
        dx_range=data.get("dx_range", data.get("dx", (0, 0))),
        dy_range=data.get("dy_range", data.get("dy", (0, 0))),
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, Rect):
        return list(value.as_tuple())
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Select the minimum jointly translated patch set for copy masking."
    )
    parser.add_argument(
        "--input",
        "-i",
        default="-",
        help="JSON problem file, or '-' to read stdin (default)",
    )
    args = parser.parse_args(argv)

    if args.input == "-":
        data = json.load(sys.stdin)
    else:
        with open(args.input, "r", encoding="utf-8") as handle:
            data = json.load(handle)

    problem = _problem_from_json(data)
    print(json.dumps(_jsonable(solve(problem).as_dict()), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
