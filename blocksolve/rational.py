"""Exact rational matrix primitives built on :class:`fractions.Fraction`.

All arithmetic in the engine is exact: integer coefficients are promoted to
``Fraction`` and no floating point value ever enters a solve.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Sequence

# A matrix is a list of rows; every entry is a Fraction after conversion.
Rat = Fraction
IntLike = int | Fraction
Matrix = list[list[Fraction]]
IntMatrix = Sequence[Sequence[int]]


def frac(x: IntLike) -> Fraction:
    """Promote an integer (or Fraction) to :class:`Fraction`."""
    if isinstance(x, Fraction):
        return x
    return Fraction(int(x))


def to_rational_matrix(matrix: Sequence[Sequence[IntLike]]) -> Matrix:
    """Convert an integer/Fraction rectangular matrix to a rational matrix."""
    return [[frac(value) for value in row] for row in matrix]


def is_zero_block(matrix: Sequence[Sequence[IntLike]] | None) -> bool:
    """Return ``True`` when ``matrix`` is ``None`` or every entry is zero.

    This is the single rule that decides whether an off-diagonal coefficient
    block creates a block-level dependency: a *zero coefficient block* never
    creates one, even if a sparse-structure listing mentions it.
    """
    if matrix is None:
        return True
    for row in matrix:
        for value in row:
            if frac(value) != 0:
                return False
    return True


def shape(matrix: Sequence[Sequence[IntLike]]) -> tuple[int, int]:
    """Return ``(rows, columns)`` and validate a rectangular matrix."""
    rows = list(matrix)
    if not rows:
        return 0, 0
    width = len(rows[0])
    for row in rows:
        if len(row) != width:
            raise ValueError("matrix rows must all have the same length")
    return len(rows), width


def mat_mul(a: Sequence[Sequence[IntLike]], b: Sequence[Sequence[IntLike]]) -> Matrix:
    """Exact matrix multiplication ``A @ B``."""
    ra, ca = shape(a)
    rb, cb = shape(b)
    if ca != rb:
        raise ValueError(f"cannot multiply {ra}x{ca} by {rb}x{cb}: inner dims differ")
    out: Matrix = [[Fraction(0) for _ in range(cb)] for _ in range(ra)]
    for i in range(ra):
        row_a = a[i]
        for k in range(ca):
            aik = frac(row_a[k])
            if aik == 0:
                continue
            row_b = b[k]
            out_row = out[i]
            for j in range(cb):
                out_row[j] += aik * frac(row_b[j])
    return out


def mat_sub(a: Sequence[Sequence[IntLike]], b: Sequence[Sequence[IntLike]]) -> Matrix:
    """Exact elementwise subtraction ``A - B``."""
    ra, ca = shape(a)
    rb, cb = shape(b)
    if (ra, ca) != (rb, cb):
        raise ValueError(f"cannot subtract {ra}x{ca} from {rb}x{cb}")
    return [[frac(a[i][j]) - frac(b[i][j]) for j in range(ca)] for i in range(ra)]


def determinant_exact(matrix: Sequence[Sequence[IntLike]]) -> Fraction:
    """Exact determinant via fraction-free Bareiss elimination.

    Returns a :class:`Fraction` (for integer input the result is an integer).
    Raises :class:`ValueError` for a non-square matrix.
    """
    n, m = shape(matrix)
    if n != m:
        raise ValueError("determinant requires a square matrix")
    if n == 0:
        return Fraction(1)
    a = [[frac(v) for v in row] for row in matrix]
    sign = 1
    prev = Fraction(1)
    for k in range(n - 1):
        pivot_row = next((r for r in range(k, n) if a[r][k] != 0), None)
        if pivot_row is None:
            return Fraction(0)
        if pivot_row != k:
            a[k], a[pivot_row] = a[pivot_row], a[k]
            sign = -sign
        pivot = a[k][k]
        for i in range(k + 1, n):
            for j in range(k + 1, n):
                a[i][j] = (a[i][j] * pivot - a[i][k] * a[k][j]) / prev
            a[i][k] = Fraction(0)
        prev = pivot
    det = a[n - 1][n - 1]
    return det if sign == 1 else -det


def solve_linear(
    a: Sequence[Sequence[IntLike]],
    b: Sequence[Sequence[IntLike]] | Sequence[IntLike],
) -> Matrix:
    """Solve ``A X = B`` exactly with Gaussian elimination over ``Fraction``.

    ``A`` must be square and invertible. ``B`` may be a rectangular matrix
    (multiple right-hand sides as columns) or a single flat vector. The return
    value is always a matrix with one column per right-hand side.
    """
    n, _ = shape(a)
    if n == 0:
        return []
    # Normalise B to a rectangular n x q matrix.
    if b and not isinstance(b[0], (list, tuple)):  # type: ignore[index]
        b_mat: Matrix = [[frac(v)] for v in b]  # type: ignore[arg-type]
    else:
        b_mat = [[frac(v) for v in row] for row in b]  # type: ignore[arg-type]
    if len(b_mat) != n:
        raise ValueError(f"A has {n} rows but B has {len(b_mat)} rows")
    q = len(b_mat[0]) if b_mat else 0
    for row in b_mat:
        if len(row) != q:
            raise ValueError("all right-hand-side columns must have equal length")

    aug: Matrix = [
        [frac(a[i][j]) for j in range(n)] + [b_mat[i][k] for k in range(q)]
        for i in range(n)
    ]

    # Forward elimination with row pivoting (no normalisation needed).
    for col in range(n):
        pivot_row = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if pivot_row is None:
            from .errors import SingularDiagonalError

            raise SingularDiagonalError(-1, f"zero pivot at column {col}")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        pivot = aug[col][col]
        for r in range(col + 1, n):
            factor = aug[r][col] / pivot
            if factor == 0:
                continue
            for c in range(col, n + q):
                aug[r][c] -= factor * aug[col][c]
            aug[r][col] = Fraction(0)

    # Back substitution.
    x: Matrix = [[Fraction(0) for _ in range(q)] for _ in range(n)]
    for i in range(n - 1, -1, -1):
        diag = aug[i][i]
        for k in range(q):
            rhs = aug[i][n + k]
            for j in range(i + 1, n):
                rhs -= aug[i][j] * x[j][k]
            x[i][k] = rhs / diag
    return x


def fraction_to_string(value: Fraction) -> str:
    """Render a Fraction as ``"3/2"`` (or ``"3"`` for integers)."""
    return str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"


def matrix_to_strings(matrix: Iterable[Iterable[Fraction]]) -> list[list[str]]:
    return [[fraction_to_string(v) for v in row] for row in matrix]
