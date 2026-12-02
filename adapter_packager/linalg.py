"""Exact linear algebra over the rationals.

Shape conventions
=================

A *weight difference* ``D`` is ``d x n``: ``d`` output rows, ``n`` input
columns.  Every adapter stores two low-rank factors whose product (honouring
the layer's transpose convention) yields a contribution of rank at most ``r``.

        plain     :  D_adapter = A @ B        A: d x r,  B: r x n
        transposed:  D_adapter = A.T @ B.T    A: r x d,  B: n x r

All routines below use ``fractions.Fraction``; there is no floating point,
so rank and independence are exact decisions.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, List, Sequence, Tuple

from .rational import NumberLike, to_fraction


Matrix = List[List[Fraction]]


# ---------------------------------------------------------------------------
# construction / inspection
# ---------------------------------------------------------------------------

def matrix(rows: Iterable[Iterable[NumberLike]]) -> Matrix:
    out = [[to_fraction(v) for v in row] for row in rows]
    if not out:
        return out
    width = len(out[0])
    for index, row in enumerate(out):
        if len(row) != width:
            raise ValueError(f"row {index} has {len(row)} entries, expected {width}")
    return out


def shape(mat: Matrix) -> Tuple[int, int]:
    return (len(mat), len(mat[0]) if mat else 0)


def zeros(rows: int, cols: int) -> Matrix:
    return [[Fraction(0)] * cols for _ in range(rows)]


def add(left: Matrix, right: Matrix) -> Matrix:
    if shape(left) != shape(right):
        raise ValueError(f"shape mismatch {shape(left)} vs {shape(right)}")
    return [[a + b for a, b in zip(lrow, rrow)] for lrow, rrow in zip(left, right)]


def scale(mat: Matrix, scalar: Fraction) -> Matrix:
    return [[scalar * v for v in row] for row in mat]


def multiply(left: Matrix, right: Matrix) -> Matrix:
    if not left or not right:
        raise ValueError("cannot multiply an empty matrix")
    rows, inner = shape(left)
    if inner != shape(right)[0]:
        raise ValueError(
                f"inner dimension mismatch: {inner} vs {shape(right)[0]}"
        )
    cols = shape(right)[1]
    out: Matrix = []
    for lrow in left:
        acc = [Fraction(0)] * cols
        for k, factor in enumerate(lrow):
            if factor == 0:
                continue
            rrow = right[k]
            for j in range(cols):
                if rrow[j] != 0:
                    acc[j] += factor * rrow[j]
        out.append(acc)
    return out


def transpose(mat: Matrix) -> Matrix:
    rows, cols = shape(mat)
    if rows == 0 or cols == 0:
        return []
    return [[mat[r][c] for r in range(rows)] for c in range(cols)]


def columns_as_vectors(mat: Matrix) -> List[List[Fraction]]:
    rows, cols = shape(mat)
    return [[mat[r][c] for r in range(rows)] for c in range(cols)]


def vectors_as_columns(vectors: Sequence[Sequence[Fraction]]) -> Matrix:
    if not vectors:
        return []
    rows = len(vectors[0])
    for index, vec in enumerate(vectors):
        if len(vec) != rows:
            raise ValueError(f"vector {index} has {len(vec)} entries, expected {rows}")
    return [[vectors[c][r] for c in range(len(vectors))] for r in range(rows)]


# ---------------------------------------------------------------------------
# row reduction
# ---------------------------------------------------------------------------

def rref(mat: Matrix) -> Tuple[Matrix, List[int]]:
    """Return ``(reduced_copy, pivot_columns)`` without mutating the input."""
    work = [[Fraction(v) for v in row] for row in mat]
    if not work:
        return work, []
    rows, cols = shape(work)
    pivots: List[int] = []
    pivot_row = 0
    for col in range(cols):
        pivot = next((r for r in range(pivot_row, rows) if work[r][col] != 0), None)
        if pivot is None:
            continue
        work[pivot_row], work[pivot] = work[pivot], work[pivot_row]
        inverse = Fraction(1) / work[pivot_row][col]
        work[pivot_row] = [v * inverse for v in work[pivot_row]]
        for r in range(rows):
            if r == pivot_row:
                continue
            factor = work[r][col]
            if factor != 0:
                work[r] = [
                        v - factor * pv
                        for v, pv in zip(work[r], work[pivot_row])
                ]
        pivots.append(col)
        pivot_row += 1
        if pivot_row == rows:
            break
    return work, pivots


def rank(mat: Matrix) -> int:
    return len(rref(mat)[1])


def rank_of_columns(vectors: Sequence[Sequence[Fraction]]) -> int:
    return rank(vectors_as_columns(vectors))


# ---------------------------------------------------------------------------
# column-space basis and shortfall reporting
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ColumnBasis:
    """A maximal independent set of *columns*, in original order.

    ``pivot_columns`` indexes the source columns kept by greedy left-to-right
    elimination; ``vectors`` holds those columns unchanged (no normalisation),
    so a stored base is literally a subset-style span of the caller's numbers.
    """

    source_columns: int
    pivot_columns: Tuple[int, ...]
    vectors: Tuple[Tuple[Fraction, ...], ...]

    @property
    def dimension(self) -> int:
        return len(self.pivot_columns)


def select_independent_columns(mat: Matrix) -> ColumnBasis:
    """Greedily keep columns that increase the accumulated rank exactly."""
    rows, cols = shape(mat)
    kept: List[int] = []
    vectors: List[List[Fraction]] = []
    for col in range(cols):
        candidate = [mat[r][col] for r in range(rows)]
        if rank_of_columns(vectors + [candidate]) > len(vectors):
            kept.append(col)
            vectors.append(candidate)
    return ColumnBasis(
            source_columns=cols,
            pivot_columns=tuple(kept),
            vectors=tuple(tuple(v) for v in vectors),
    )


@dataclass(frozen=True)
class UnfitColumn:
    """One independent direction that does not fit a slot budget."""

    source_column: int
    label: str
    vector: Tuple[Fraction, ...]

    def describe(self) -> str:
        return f"{self.label} (source column {self.source_column})"


@dataclass(frozen=True)
class IndependentDirections:
    """Why a shared group needs more slots than it has.

    ``required_dimension`` is the exact minimal common column-space dimension.
    ``independent_columns`` lists all mutually independent source columns in
    canonical greedy order; the first one provides a basis.  ``unfit_columns``
    are those beyond the slot budget, each reported with a human label and its
    actual vector so the shortfall is concrete.
    """

    slots: int
    required_dimension: int
    layers: Tuple[str, ...]
    independent_columns: Tuple[int, ...]
    unfit_columns: Tuple[UnfitColumn, ...]

    @property
    def short_by(self) -> int:
        return max(0, self.required_dimension - self.slots)

    def describe(self) -> str:
        if not self.unfit_columns:
            return (
                    f"{self.required_dimension} independent direction(s) fit "
                    f"in {self.slots} slot(s)"
            )
        detail = "; ".join(col.describe() for col in self.unfit_columns)
        return (
                f"need {self.required_dimension} independent slot(s) for layers "
                f"{list(self.layers)}, only {self.slots} available; "
                f"independent and unfit: {detail}"
        )


class PackingError(Exception):
    """Base class for packager rejections."""


class InsufficientSlots(PackingError):
    """A declared shared group cannot host its differences exactly."""

    def __init__(self, diagnosis: IndependentDirections) -> None:
        self.diagnosis = diagnosis
        super().__init__(diagnosis.describe())


# ---------------------------------------------------------------------------
# solving for coefficients
# ---------------------------------------------------------------------------

def solve_in_span(
        basis: Sequence[Sequence[Fraction]],
        target: Sequence[Fraction],
) -> List[Fraction]:
    """Exact coefficients ``c`` with ``sum c_i * basis_i == target``.

    ``basis`` holds column vectors of common length ``len(target)``.  Raises
    ``ValueError`` when the target lies outside the span; callers construct the
    basis from the target columns, so this only guards against logic errors.
    """
    rows = len(target)
    width = len(basis)
    if width == 0:
        if any(v != 0 for v in target):
            raise ValueError("nonzero target outside the zero-dimensional span")
        return []
    augmented: Matrix = [
            [basis[c][r] for c in range(width)] + [target[r]]
            for r in range(rows)
    ]
    reduced, pivots = rref(augmented)
    if any(pivot == width for pivot in pivots):
        raise ValueError("target is not in the span of the basis")
    solution = [Fraction(0)] * width
    for row_index, pivot in enumerate(pivots):
        if pivot < width:
            solution[pivot] = reduced[row_index][width]
    return solution


def linear_combination(
        basis: Sequence[Sequence[Fraction]],
        coefficients: Sequence[Fraction],
        size: int | None = None,
) -> List[Fraction]:
    """Sum ``coefficients[i] * basis[i]``.

    ``size`` fixes the output length; it is required when ``basis`` is empty
    so that the zero vector has the right dimension.
    """
    if len(basis) != len(coefficients):
        raise ValueError("one coefficient per basis vector required")
    if not basis:
        if size is None:
            return []
        return [Fraction(0)] * size
    out = [Fraction(0)] * len(basis[0])
    for vec, coef in zip(basis, coefficients):
        if coef == 0:
            continue
        for r in range(len(out)):
            out[r] += coef * vec[r]
    return out
