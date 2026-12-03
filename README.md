# Fibre-intersection scan comparison (`fiber_match`)

Forensic module that answers: **could these two transmitted-light scans of paper
come from the same sheet?** It registers the typed fibre-intersection points of
one scan onto the other under the scanner's symmetry group — page flip (mirror),
quarter turns (0/90/180/270°) and integer translation — with a configurable
coordinate tolerance, one-to-one and type preserving.

Python 3.11, standard library only. No dependencies, no network access.

## Files

| Path | Purpose |
| --- | --- |
| `fiber_match.py` | The module (pure stdlib). |
| `tests/test_fiber_match.py` | Unit tests, including an independent brute-force reference. |

## Public API

```python
from fiber_match import (
    Point, Rect, Scan, Transform, MatchConfig, MatchStatus,
    PointPair, Placement, MatchResult, compare_scans, compare, orientations,
)
```

### Inputs

```python
Scan(points=[(x, y, kind), ...], windows=[...], blocked=[...])
```

* `points` — typed intersections. Either `Point(x, y, kind)` or a plain
  `(x, y, kind)` triple. `x`, `y` are **integers**; `kind` is any hashable type
  tag. Original indices are preserved in the output.
* `windows` — rectangles of the scanned area. Either `Rect(x_min, y_min, x_max,
  y_max)` or a plain 4-tuple. **Closed/inclusive** on all four edges.
  An **empty** `windows` sequence means the whole plane is visible.
* `blocked` — fold/crease rectangles that hide points. They take precedence over
  windows.

`Rect.from_xywh(x, y, width, height)` is a convenience constructor.
`Scan.is_visible(x, y)`, `Scan.visible_indices()` and `Scan.visible_points()`
expose the visibility rule.

Visibility rule: a point is observable iff it lies in at least one window (or
anywhere when no window was given) **and** in no blocked rectangle. Points
outside windows and inside occlusions are neither matched nor counted as
evidence that a counterpart is missing — in either direction.

### Transformations

```python
Transform(mirrored=False, quarter_turns=0, dx=0, dy=0)
```

Applies mirror (about the y axis), then a counter-clockwise quarter turn, then
integer translation:

```
mirrored:        (x, y) -> (-x,  y)
turns 0/1/2/3:   (x,y) | (y,-x) | (-x,-y) | (-y,x)
translation:     (x, y) -> (x + dx, y + dy)
```

`quarter_turns` is normalised mod 4. `apply_xy` / `inverse_xy` and
`apply` / `inverse` are exact integer operations, mutually inverse. The eight
linear orientations come from `orientations()`.

### Policy — `MatchConfig`

| Field | Default | Meaning |
| --- | --- | --- |
| `tolerance` | `1.0` | Max coordinate error, ≥ 0. |
| `metric` | `"euclidean"` | Or `"chebyshev"` (both coordinate deltas ≤ tolerance). |
| `evidence_threshold` | `3` | Minimum pairs for a placement to count as evidence. |
| `max_translation` | `None` | Bound `max(|dx|, |dy|) <= value`. |
| `translation_box` | `None` | Exact inclusive `Rect` for `(dx, dy)`. |
| `require_global_consistency` | `True` | See result policy. |
| `max_unexplained` | `0` | Tolerated genuinely visible-but-unmatched points. |

Invalid values raise `ValueError` / `TypeError` at construction.

### Result — `MatchResult`

| Attribute | Meaning |
| --- | --- |
| `best_count` | Highest number of one-to-one pairs found. |
| `placements` | Every distinct placement attaining `best_count`, deterministically ordered. |
| `status` | `MatchStatus` verdict, see below. |
| `evidence_threshold` | Echo of the policy value. |
| `is_certain` / `is_ambiguous` | Convenience predicates. |
| `best_pairings` | Pairs of the **sole** globally consistent winner, else `None`. |

`Placement` holds `transform`, `count`, `pairs` (tuple of `PointPair`),
`unexplained_a` / `unexplained_b` (original indices), `unexplained`, and
`globally_consistent`. `PointPair` holds `a_index`, `b_index`, `a`, `b`,
`distance` (residual after the transform).

### Status semantics

| Status | Meaning |
| --- | --- |
| `certain_match` | Exactly one highest placement reached the threshold **and** it explains every point visible in both scans. |
| `ambiguous_match` | Two or more distinct highest placements reached the threshold; all are kept, none is preferred. |
| `partial_match` | A single highest placement reached the threshold but left genuinely visible points unexplained — e.g. local windows each fit while no one transform explains the whole sheet. |
| `no_match` | Even the highest count is below the evidence threshold. |

Unmatched points that project outside the counterpart's window or into its fold
occlusion are **excused**: they neither lower the score nor make a page-level
match `partial`. `max_unexplained` slackens the count of genuine mismatches.

### Entry points

```python
result = compare_scans(Scan(...), Scan(...), MatchConfig(...))  # or config=None
result = compare(points_a, points_b,
                 windows_a=..., blocked_a=...,
                 windows_b=..., blocked_b=..., config=...)
```

## What is guaranteed

* **Exhaustive translation search.** Both coordinate sets are integral, so any
  translation that can put a pair within tolerance is `(b - a) + offset` for an
  integral offset inside the tolerance region. Those candidates are enumerated,
  plus every mirror/turn orientation; the translation bounds filter them.
* **Optimal matching per placement.** Each candidate transform gets a maximum
  bipartite matching (Hopcroft–Karp) over same-type, within-tolerance edges,
  so points are never reused and the per-placement count is the true maximum.
  A type-multiplicity upper bound prunes placements that cannot beat the
  incumbent, without pruning ties.
* **Ambiguity preserved.** Every distinct highest-scoring placement is returned
  (a different mirror/turn is always distinct, even with identical pair sets;
  translations that yield the *same* pair set are merged, keeping the lowest
  total residual, since they are the same evidence at the stated tolerance).
* **Local-does-not-imply-global.** A unique high score that leaves visible
  points unexplained is `partial_match`, never `certain_match`, and
  `best_pairings` is withheld in that case.
* Deterministic output for identical inputs.

Complexity: `O(8 * nA * nB * |offsets|)` candidate generation plus one maximum
matching per surviving candidate; suitable for hundreds of intersections at
small tolerances.

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```

## Verification scope (what the tests actually exercise)

All tests use locally synthesised data; no real scans or external material are
used. The suite (55 tests) covers:

* transform algebra: inverse round-trip for all 8 orientations over a grid,
  quarter turns, mirror-before-turn order, normalisation;
* rectangle/visibility semantics: closed edges, negative coordinates, empty
  windows meaning "whole plane", multiple-window union, occlusion precedence;
* exact registration for every orientation with a known translation, type
  preservation, one-to-one greediness (no point reuse), duplicate points,
  empty/all-hidden inputs;
* tolerance: exact boundary inclusivity (Euclidean distance exactly 5 at
  tolerance 5, and rejection just below), jitter absorption, Euclidean vs
  Chebyshev on a diagonal offset, tolerance 0;
* translation bounds: `max_translation` inclusive bound, `translation_box`,
  tolerance still applying inside the box;
* windows and occlusions: non-matchable outside/inside points, excused
  absences that keep a match certain, absence of shadow matches;
* ambiguity: mirror-symmetric page, repeating-pattern translation tie,
  rotational symmetry, tie-only-at-top-score, no spurious duplicates for
  generic asymmetric sets;
* local patches: two windows fitting independently yet no global transform
  (`ambiguous`), a unique local winner reported as `partial`, explicit waiver
  of global consistency, excused points not degrading a page match;
* determinism, input validation, and an independent brute-force reference
  agreeing on the best count for randomised exact, tolerant Euclidean, and
  Chebyshev inputs, plus constructed transformed sets.

Known limits, stated honestly rather than papered over: the module returns the
maximum pair count and the top placements, not a probability; when several top
placements exist it reports them all but does not rank them by residual error;
and ambiguity/partial classification depends on the caller choosing an evidence
threshold and translation bounds suited to the physical scanner.
