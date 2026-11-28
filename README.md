# Copy-mask patch selector (印务端遮盖片选择模块)

A pure-Python 3.11 module that picks a minimum set of opaque patches for a
copy mask. The patches all move together; the chosen set must cover every
sensitive cell for *every* allowed horizontal/vertical displacement while
never covering a required marker.

No third-party dependencies are used; only the standard library is imported.

## Model

- Coordinates are integers, rectangles are half open:
  `[x0, x1) x [y0, y1)`. `(x0, y0)` is the lower-left cell; `(x1, y1)` is one
  past the upper-right cell.
- Edge-adjacent patches share no cell, but their union may cover a region
  (e.g. `[0, 2)` and `[2, 4)` together cover `[0, 4)`).
- A displacement `(dx, dy)` is allowed when
  `dx_min <= dx <= dx_max` and `dy_min <= dy <= dy_max`; every point of that
  box must work. Ranges are inclusive integer ranges.
- A patch cell `q` covers `q + (dx, dy)` at shift `(dx, dy)`.

Two equivalences make the problem exact and static:

| requirement | equivalent static condition |
| --- | --- |
| every sensitive cell covered at every allowed shift | the expanded region `S - D = [x0-dx_max, x1-dx_min) x [y0-dy_max, y1-dy_min)` is contained in the union of selected patches |
| no marker cell covered at any allowed shift | a patch touching the expanded marker region `M - D` may never be selected |

The solver splits the expanded sensitive regions into atomic rectangles (each
atom has the same patch-coverage signature), groups equal-signature atoms,
and enumerates all `2^n` subsets (`n <= 16`, so at most 65 536 subsets).
Therefore the result is a proven optimum: fewest patches, ties broken by
ascending patch id.

## Public API

```python
from mask_selector import (
    Rect, Patch, Problem, Solution,
    select_patches, solve, evaluate_subset,
)
```

### `Rect(x0, y0, x1, y1)`
Frozen dataclass, half-open integer rectangle. Validates integer coordinates
and `x0 < x1`, `y0 < y1`. Helpers: `width`, `height`, `area`, `as_tuple()`,
`translated(dx, dy)`, `contains_cell`, `contains_rect`, `intersects`,
`intersection`, `cells()`.

### `Patch(patch_id, rect)`
`patch_id` is an `int` or non-empty `str`; ids within one problem must be
unique and all of the same type. `rect` may be a `Rect` or a 4-tuple.

### `Problem(sensitive, markers=(), patches=(), dx_range=(0, 0), dy_range=(0, 0))`
- `sensitive`, `markers`: iterables of `Rect` / 4-tuples. Overlapping
  sensitive rectangles are accepted and counted as a union.
- `patches`: iterables of `Patch`, `(id, rect)`, or `{"id": ..., "rect": ...}`.
- `dx_range` / `dy_range`: `(min, max)` inclusive int ranges, or a single int
  for an exact shift. `min <= max` is enforced.
- More than `MAX_PATCHES = 16` candidate patches raises `ValueError`.

### `solve(problem) -> Solution`
Exact optimum. Fields:

- `feasible`, `selected` (tuple of ids, ascending), `count`
- `excluded_patches`: every candidate rejected because it intersects an
  expanded marker region, so it could cover the marker at some allowed shift.
- `reason`: human-readable summary.
- Infeasible only:
  - `candidate`: the marker-safe subset with the largest total sensitive area
    covered (ties: fewer patches, then smaller id tuple).
  - `witness_shift`: a concrete allowed `(dx, dy)`.
  - `witness_exposed_regions`: exact rectangles of all sensitive cells that
    `candidate` leaves uncovered at that shift.
  - `witness_exposed_cells`: the same cells, row-major, capped at
    `MAX_WITNESS_CELLS = 10 000`; `witness_exposed_count` is always exact and
    `witness_exposed_truncated` says whether the list was capped.
  - `witness_marker_cells` / `witness_marker_count` /
    `witness_marker_regions`: marker cells covered at that shift (empty when
    the candidate is marker-safe). This is the check that the witness shift is
    otherwise legal.

`Solution.as_dict()` returns a JSON-serialisable mapping with the same data.

### `select_patches(sensitive, markers=(), patches=(), dx_range=(0, 0), dy_range=(0, 0)) -> Solution`
Thin wrapper that builds a `Problem` and calls `solve`.

### `evaluate_subset(problem, patch_ids) -> dict`
Independent checker, useful for validating any candidate set (not just the
optimum). Scans shifts in `(dy, dx)` order and stops at the first violating
shift. Returns:

```python
{
  "valid": bool,
  "selected": tuple_of_ids,
  "shifts_checked": int,
  "first_violation": None | {
      "shift": (dx, dy),
      "exposed_cells": ..., "exposed_count": int,
      "exposed_regions": ..., "exposed_truncated": bool,
      "marker_cells": ..., "marker_count": int, "marker_regions": ...,
  },
}
```

Unknown ids raise `KeyError`; repeated ids raise `ValueError`.

## Command line

```bash
python3 mask_selector.py --input problem.json
python3 mask_selector.py < problem.json      # stdin is the default
```

Input JSON:

```json
{
  "sensitive": [[0, 0, 2, 2]],
  "markers": [[4, 0, 6, 2]],
  "patches": [[1, [0, 0, 2, 2]], {"id": 2, "rect": [-1, -1, 3, 3]}],
  "dx_range": [-1, 1],
  "dy_range": [0, 0]
}
```

`dx`/`dy` are accepted as aliases for `dx_range`/`dy_range`. Output is the
JSON form of `Solution.as_dict()`, pretty-printed.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

## What the tests verify

All assertions run against real executions of the module; no expected value
is hand-waved.

- `tests/test_selection.py` — minimum count, id tie-break, abutting-patch
  union, corner-only contact not covering, multiple sensitive rects, empty
  sensitive input, marker exclusion (including markers inside a sensitive
  area), string ids, id validation.
- `tests/test_shift.py` — zero/positive/asymmetric shift ranges, the expanded
  coverage requirement, the expanded marker band, abutting patches that only
  work jointly under shift, and `evaluate_subset` shift counting and
  violation reporting.
- `tests/test_crosscheck.py` — 220 seeded random instances compared against a
  naive cell-level brute force that shares no solver code (count, ids,
  excluded patches, best candidate, exact exposed cell set, marker safety),
  plus checks that no smaller subset of the optimum is valid, and a
  duplicate-patch tie-break sweep. The random generator deliberately produces
  both feasible and infeasible cases (asserted).
- `tests/test_geometry.py` — randomized properties for disjoint
  decomposition, rectangle subtraction, union area and atom containment.
- `tests/test_api.py` — `Rect` semantics and validation, `Problem` limits
  (16 patches accepted, 17 rejected), `Solution.as_dict`, overlap handling,
  the `MAX_WITNESS_CELLS` cap, a 16-patch all-must-be-used instance, a
  greedy-defeating instance, and the JSON CLI end to end (stdin and file).

## Known limits

- The solver is exact but exponential in the number of candidate patches;
  the task caps this at 16, where the full subset enumeration is around
  65 536 leaves. A 16-patch stress run in this workspace completes in well
  under a second.
- Coordinates are unbounded Python ints; runtime depends on the number of
  rectangle boundaries, not on coordinate magnitude.
- The exposed-cell witness list is capped at `MAX_WITNESS_CELLS` for size;
  the exact count and region rectangles are always present.
