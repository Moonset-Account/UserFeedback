"""Double-sided ink show-through classification.

Physical / acquisition model
-----------------------------
A sheet of paper carries two independent ink patterns.  At one aligned cell
(r, c) let ``f`` be the front-side ink amount and ``b`` the back-side ink
amount.  Ink darkens the paper, so with paper-white brightness ``W``:

* true front-photo brightness::

      F = W - f - alpha * b          (back ink shows through to the front)

* true back-photo brightness::

      B = W - b - beta  * f          (front ink shows through to the back)

The same coefficient pair ``(alpha, beta)`` is shared by every cell of one
sheet.  Ink amounts come from a finite set of levels ``levels`` (which always
contains 0).

Each photograph is quantised with step ``q`` into integer codes
``0 .. max_code``.  For an ordinary code ``v`` the true brightness satisfies
``v <= brightness < v + q``.  A pixel quantised to ``max_code`` is *saturated*:
only the lower bound ``brightness >= max_code`` is known (the highlight end of
the range).  Negative true brightness is clipped to code 0.

The back photograph is registered to the front by mirroring it according to
``mirror`` (``"h"`` horizontal flip, ``"v"`` vertical flip, ``None`` already
aligned).

Given candidate coefficient pairs, a pair is *feasible* when every cell has at
least one ink assignment ``(f, b)`` consistent with both quantised
photographs.  Aggregating every feasible assignment over every feasible pair
gives:

* ``definite_front`` -- front ink is strictly positive in every feasible
  full-page decomposition;
* ``definite_blank`` -- front ink is zero in every feasible full-page
  decomposition (the cell may still carry back-side ink that shows through);
* ``unknown``       -- feasible decompositions exist both with and without
  front ink.

Everything in this module is deterministic, uses only the standard library and
operates on synthetic in-memory matrices; no I/O, accounts or external systems
are involved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "MIRROR_H",
    "MIRROR_V",
    "quantize_brightness",
    "brightness_matches",
    "mirror_index",
    "flip_matrix",
    "cell_options",
    "pair_feasible",
    "analyze",
    "simulate_page",
    "make_witness",
    "validate_decomposition",
    "AnalysisResult",
]

MIRROR_H = "h"
MIRROR_V = "v"
_EPS = 1e-9


# ---------------------------------------------------------------------------
# Quantisation
# ---------------------------------------------------------------------------
def quantize_brightness(brightness: float, q: float, max_code: int) -> int:
    """Quantise a true brightness value the way the acquisition process does.

    Codes are ``floor(brightness / q) * q`` clipped into ``[0, max_code]``.
    Reaching ``max_code`` marks highlight saturation (only a lower brightness
    bound survives).
    """
    if brightness < 0:
        return 0
    code = int(int(brightness // q) * q)
    if code >= max_code:
        return max_code
    return code


def brightness_matches(
    brightness: float, code: int, q: float, max_code: int, saturated: bool
) -> bool:
    """Check whether a true brightness is consistent with an observed code.

    Ordinary code ``v`` means ``v <= brightness < v + q``.  A saturated code
    means ``brightness >= max_code`` only.
    """
    if saturated:
        return brightness >= max_code - _EPS
    if brightness < code - _EPS:
        return False
    return brightness < code + q - _EPS


# ---------------------------------------------------------------------------
# Mirror registration
# ---------------------------------------------------------------------------
def mirror_index(
    r: int, c: int, rows: int, cols: int, mirror: Optional[str]
) -> Tuple[int, int]:
    """Return the back-photo pixel that aligns with front cell ``(r, c)``."""
    if mirror == MIRROR_H:
        return r, cols - 1 - c
    if mirror == MIRROR_V:
        return rows - 1 - r, c
    if mirror is None:
        return r, c
    raise ValueError(f"unknown mirror direction: {mirror!r}")


def flip_matrix(matrix: Sequence[Sequence[int]], mirror: Optional[str]) -> List[List[int]]:
    """Mirror a whole matrix so that it is aligned with the front side."""
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    out = [[0] * cols for _ in range(rows)]
    for r in range(rows):
        for c in range(cols):
            br, bc = mirror_index(r, c, rows, cols, mirror)
            out[r][c] = matrix[br][bc]
    return out


# ---------------------------------------------------------------------------
# Per-cell / per-pair feasibility
# ---------------------------------------------------------------------------
def _front_brightness(f: float, b: float, alpha: float, W: float) -> float:
    return W - f - alpha * b


def _back_brightness(f: float, b: float, beta: float, W: float) -> float:
    return W - b - beta * f


def cell_options(
    front_code: int,
    back_code: int,
    front_sat: bool,
    back_sat: bool,
    levels: Sequence[float],
    alpha: float,
    beta: float,
    W: float,
    q: float,
    max_code: int,
) -> List[Tuple[float, float]]:
    """All ink pairs ``(f, b)`` consistent with one aligned cell."""
    options: List[Tuple[float, float]] = []
    for f in levels:
        for b in levels:
            fb = _front_brightness(f, b, alpha, W)
            bb = _back_brightness(f, b, beta, W)
            if brightness_matches(fb, front_code, q, max_code, front_sat) and \
               brightness_matches(bb, back_code, q, max_code, back_sat):
                options.append((f, b))
    return options


def pair_feasible(
    front: Sequence[Sequence[int]],
    back: Sequence[Sequence[int]],
    front_sat: Sequence[Sequence[bool]],
    back_sat: Sequence[Sequence[bool]],
    levels: Sequence[float],
    alpha: float,
    beta: float,
    W: float,
    q: float,
    max_code: int,
    mirror: Optional[str],
) -> Optional[Dict[Tuple[int, int], List[Tuple[float, float]]]]:
    """Return per-cell feasible ink options for a coefficient pair.

    Returns ``None`` when the pair contradicts at least one cell.
    """
    rows = len(front)
    cols = len(front[0]) if rows else 0
    all_options: Dict[Tuple[int, int], List[Tuple[float, float]]] = {}
    for r in range(rows):
        for c in range(cols):
            br, bc = mirror_index(r, c, rows, cols, mirror)
            opts = cell_options(
                front[r][c],
                back[br][bc],
                front_sat[r][c],
                back_sat[br][bc],
                levels,
                alpha,
                beta,
                W,
                q,
                max_code,
            )
            if not opts:
                return None
            all_options[(r, c)] = opts
    return all_options


# ---------------------------------------------------------------------------
# Result container and full analysis
# ---------------------------------------------------------------------------
@dataclass
class AnalysisResult:
    rows: int
    cols: int
    feasible: bool
    definite_front: List[List[bool]] = field(default_factory=list)
    definite_blank: List[List[bool]] = field(default_factory=list)
    unknown: List[List[bool]] = field(default_factory=list)
    feasible_pairs: List[Tuple[float, float]] = field(default_factory=list)
    possible_front_levels: Dict[Tuple[int, int], List[float]] = field(default_factory=dict)
    witness_cell: Optional[Tuple[int, int]] = None
    witness_with_front: Optional[Dict[str, object]] = None
    witness_without_front: Optional[Dict[str, object]] = None
    contradictions: List[Dict[str, object]] = field(default_factory=list)

    def mask(self, name: str) -> List[List[bool]]:
        """Return one of the ``"definite_front"`` / ``"definite_blank"`` /
        ``"unknown"`` masks."""
        if name not in ("definite_front", "definite_blank", "unknown"):
            raise KeyError(name)
        return getattr(self, name)


def analyze(
    front: Sequence[Sequence[int]],
    back: Sequence[Sequence[int]],
    levels: Sequence[float],
    candidates: Sequence[Tuple[float, float]],
    W: float,
    q: float,
    max_code: int,
    mirror: Optional[str] = None,
    front_sat: Optional[Sequence[Sequence[bool]]] = None,
    back_sat: Optional[Sequence[Sequence[bool]]] = None,
) -> AnalysisResult:
    """Classify every cell using all feasible coefficient pairs.

    Saturation masks default to "code equals ``max_code``", which is exactly
    what :func:`quantize_brightness` emits.
    """
    rows = len(front)
    cols = len(front[0]) if rows else 0
    if len(back) != rows or any(len(row) != cols for row in back):
        raise ValueError("front and back matrices must have identical shape")
    if not levels or min(levels) != 0:
        raise ValueError("levels must be a finite non-empty set containing 0")

    if front_sat is None:
        front_sat = [[v == max_code for v in row] for row in front]
    if back_sat is None:
        back_sat = [[v == max_code for v in row] for row in back]

    levels = list(levels)
    contradictions: List[Dict[str, object]] = []
    feasible_pairs: List[Tuple[float, float]] = []
    per_pair_options: List[Dict[Tuple[int, int], List[Tuple[float, float]]]] = []

    for pair in candidates:
        alpha, beta = pair
        opts = pair_feasible(
            front, back, front_sat, back_sat, levels,
            alpha, beta, W, q, max_code, mirror,
        )
        if opts is None:
            contradictions.append(_first_contradiction(
                front, back, front_sat, back_sat, levels,
                alpha, beta, W, q, max_code, mirror,
            ))
        else:
            feasible_pairs.append(pair)
            per_pair_options.append(opts)

    definite_front = [[False] * cols for _ in range(rows)]
    definite_blank = [[False] * cols for _ in range(rows)]
    unknown = [[False] * cols for _ in range(rows)]

    if not feasible_pairs:
        return AnalysisResult(
            rows=rows,
            cols=cols,
            feasible=False,
            contradictions=contradictions,
        )

    possible: Dict[Tuple[int, int], set] = {}
    for r in range(rows):
        for c in range(cols):
            vals = set()
            for opts in per_pair_options:
                vals.update(f for (f, _b) in opts[(r, c)])
            possible[(r, c)] = vals
            if all(v > 0 for v in vals):
                definite_front[r][c] = True
            elif vals == {0}:
                definite_blank[r][c] = True
            else:
                unknown[r][c] = True

    possible_front_levels = {k: sorted(vals) for k, vals in possible.items()}
    result = AnalysisResult(
        rows=rows,
        cols=cols,
        feasible=True,
        definite_front=definite_front,
        definite_blank=definite_blank,
        unknown=unknown,
        feasible_pairs=feasible_pairs,
        possible_front_levels=possible_front_levels,
        contradictions=contradictions,
    )

    witness_cell = next(
        ((r, c) for r in range(rows) for c in range(cols) if unknown[r][c]),
        None,
    )
    if witness_cell is not None:
        result.witness_cell = witness_cell
        result.witness_with_front = make_witness(
            per_pair_options, feasible_pairs, witness_cell, want_zero=False,
        )
        result.witness_without_front = make_witness(
            per_pair_options, feasible_pairs, witness_cell, want_zero=True,
        )
    return result


def _first_contradiction(
    front, back, front_sat, back_sat, levels,
    alpha, beta, W, q, max_code, mirror,
) -> Dict[str, object]:
    """Locate the first cell that a rejected coefficient pair cannot explain."""
    rows = len(front)
    cols = len(front[0]) if rows else 0
    for r in range(rows):
        for c in range(cols):
            br, bc = mirror_index(r, c, rows, cols, mirror)
            opts = cell_options(
                front[r][c], back[br][bc],
                front_sat[r][c], back_sat[br][bc],
                levels, alpha, beta, W, q, max_code,
            )
            if not opts:
                return {
                    "pair": (alpha, beta),
                    "cell": (r, c),
                    "back_pixel": (br, bc),
                    "front_code": front[r][c],
                    "back_code": back[br][bc],
                    "front_saturated": front_sat[r][c],
                    "back_saturated": back_sat[br][bc],
                    "reason": "no ink level pair reproduces both quantised photographs",
                }
    raise RuntimeError("contradiction requested but none found")


# ---------------------------------------------------------------------------
# Witness construction
# ---------------------------------------------------------------------------
def make_witness(
    per_pair_options: Sequence[Dict[Tuple[int, int], List[Tuple[float, float]]]],
    feasible_pairs: Sequence[Tuple[float, float]],
    cell: Tuple[int, int],
    want_zero: bool,
) -> Dict[str, object]:
    """Build a full-page decomposition using one feasible pair.

    The target cell uses zero front ink when ``want_zero`` is true, otherwise
    strictly positive front ink.  Every other cell takes its first feasible
    assignment.
    """
    for pair, opts in zip(feasible_pairs, per_pair_options):
        target = [ob for ob in opts[cell] if (ob[0] == 0) == want_zero]
        if not target:
            continue
        front_ink: Dict[Tuple[int, int], float] = {}
        back_ink: Dict[Tuple[int, int], float] = {}
        for key, choices in opts.items():
            f, b = target[0] if key == cell else choices[0]
            front_ink[key] = f
            back_ink[key] = b
        return {
            "pair": pair,
            "front_ink": front_ink,
            "back_ink": back_ink,
            "witness_cell": cell,
            "witness_front_ink": target[0][0],
        }
    raise RuntimeError("no feasible pair supports the requested witness assignment")


def validate_decomposition(
    decomposition: Dict[str, object],
    front: Sequence[Sequence[int]],
    back: Sequence[Sequence[int]],
    W: float,
    q: float,
    max_code: int,
    mirror: Optional[str],
    front_sat: Optional[Sequence[Sequence[bool]]] = None,
    back_sat: Optional[Sequence[Sequence[bool]]] = None,
) -> List[str]:
    """Independently re-check a witness decomposition against both photographs.

    Returns a list of violation strings; an empty list means every cell is
    consistent (used by the test-suite as an oracle).
    """
    if front_sat is None:
        front_sat = [[v == max_code for v in row] for row in front]
    if back_sat is None:
        back_sat = [[v == max_code for v in row] for row in back]
    alpha, beta = decomposition["pair"]
    fmap = decomposition["front_ink"]
    bmap = decomposition["back_ink"]
    rows = len(front)
    cols = len(front[0]) if rows else 0
    errors: List[str] = []
    for r in range(rows):
        for c in range(cols):
            f = fmap[(r, c)]
            b = bmap[(r, c)]
            br, bc = mirror_index(r, c, rows, cols, mirror)
            fb = _front_brightness(f, b, alpha, W)
            bb = _back_brightness(f, b, beta, W)
            if not brightness_matches(fb, front[r][c], q, max_code, front_sat[r][c]):
                errors.append(
                    f"front cell {(r, c)}: brightness {fb} inconsistent with "
                    f"code {front[r][c]} (saturated={front_sat[r][c]})"
                )
            if not brightness_matches(bb, back[br][bc], q, max_code, back_sat[br][bc]):
                errors.append(
                    f"back cell {(br, bc)} aligned to {(r, c)}: brightness {bb} "
                    f"inconsistent with code {back[br][bc]} "
                    f"(saturated={back_sat[br][bc]})"
                )
    return errors


# ---------------------------------------------------------------------------
# Forward simulation (test-data generation helper)
# ---------------------------------------------------------------------------
def simulate_page(
    front_ink: Sequence[Sequence[float]],
    back_ink: Sequence[Sequence[float]],
    alpha: float,
    beta: float,
    W: float,
    q: float,
    max_code: int,
    mirror: Optional[str] = None,
) -> Tuple[List[List[int]], List[List[int]], List[List[bool]], List[List[bool]]]:
    """Render quantised front/back photographs from two ground-truth pages.

    The back ink matrix is given in front-aligned coordinates; the returned
    back photograph is mirrored back into its native camera orientation.
    """
    rows = len(front_ink)
    cols = len(front_ink[0]) if rows else 0
    front_codes = [[0] * cols for _ in range(rows)]
    back_codes = [[0] * cols for _ in range(rows)]
    front_sat = [[False] * cols for _ in range(rows)]
    back_sat = [[False] * cols for _ in range(rows)]

    for r in range(rows):
        for c in range(cols):
            f = front_ink[r][c]
            b = back_ink[r][c]
            fb = _front_brightness(f, b, alpha, W)
            bb = _back_brightness(f, b, beta, W)
            fv = quantize_brightness(fb, q, max_code)
            bv = quantize_brightness(bb, q, max_code)
            front_codes[r][c] = fv
            front_sat[r][c] = fv == max_code
            # Emit the back photo in its native (un-registered) orientation.
            br, bc = mirror_index(r, c, rows, cols, mirror)
            back_codes[br][bc] = bv
            back_sat[br][bc] = bv == max_code
    return front_codes, back_codes, front_sat, back_sat
