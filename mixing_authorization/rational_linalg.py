"""Exact rational linear algebra used by the mixing authorization module.

The public API intentionally uses :class:`fractions.Fraction` and tuples rather
than floating-point arrays.  A mixing decision must not depend on rounding at
the boundary of a rational linear span.
"""

from __future__ import annotations

from fractions import Fraction
from collections.abc import Sequence
from typing import TypeAlias, Union

RationalLike: TypeAlias = Union[int, Fraction, str, float]
Vector: TypeAlias = tuple[Fraction, ...]
Matrix: TypeAlias = tuple[tuple[Fraction, ...], ...]

__all__ = [
    "RationalLike",
    "Vector",
    "Matrix",
    "to_fraction",
    "as_vector",
    "as_matrix",
    "dot",
    "add_vectors",
    "scale_vector",
    "rref",
    "row_space_basis",
    "solve_row_combination",
    "is_in_row_space",
    "null_space_basis",
    "orthogonal_obstruction",
    "row_space_contains",
]


def to_fraction(value: RationalLike, name: str = "value") -> Fraction:
    """Convert an integer, fraction, decimal string, or float to ``Fraction``.

    Float inputs are converted to the exact binary value they represent.  For
    human-written decimal coefficients, pass a string such as ``"0.1"`` so the
    intended decimal rational is preserved.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name} is an empty rational")
        try:
            if "/" in text:
                numerator_text, denominator_text = text.split("/", 1)
                return Fraction(int(numerator_text.strip()), int(denominator_text.strip()))
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name!r} is not a rational number: {value!r}") from exc
    raise TypeError(f"{name} must be a rational number, got {type(value)!r}")


def as_vector(values: Sequence[RationalLike], name: str = "vector") -> Vector:
    """Normalize a one-dimensional sequence of rational coefficients."""
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of rational coefficients")
    vector = tuple(to_fraction(item, f"{name}[{index}]") for index, item in enumerate(values))
    if not vector:
        raise ValueError(f"{name} must contain at least one coefficient")
    return vector


def as_matrix(
    rows: Sequence[Sequence[RationalLike]],
    name: str = "matrix",
    *,
    allow_empty: bool = False,
    width: int | None = None,
) -> Matrix:
    """Normalize a rectangular rational matrix to nested ``Fraction`` tuples."""
    if isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence):
        raise TypeError(f"{name} must be a sequence of rows")

    matrix = tuple(
        as_vector(row, f"{name}[{row_index}]")
        for row_index, row in enumerate(rows)
    )
    if not matrix:
        if not allow_empty:
            raise ValueError(f"{name} must contain at least one row")
        if width is None:
            return ()
        return ()

    column_count = len(matrix[0])
    if column_count == 0:
        raise ValueError(f"{name} rows must not be empty")
    if width is not None and column_count != width:
        raise ValueError(
            f"{name} has {column_count} columns; expected {width}"
        )
    for row_index, row in enumerate(matrix[1:], start=1):
        if len(row) != column_count:
            raise ValueError(
                f"{name} is not rectangular: row 0 has {column_count} columns, "
                f"row {row_index} has {len(row)}"
            )
    return matrix


def dot(left: Vector, right: Vector) -> Fraction:
    """Exact dot product of two equal-length vectors."""
    if len(left) != len(right):
        raise ValueError("cannot dot vectors of different lengths")
    return sum((a * b for a, b in zip(left, right)), Fraction(0))


def add_vectors(left: Vector, right: Vector) -> Vector:
    if len(left) != len(right):
        raise ValueError("cannot add vectors of different lengths")
    return tuple(a + b for a, b in zip(left, right))


def scale_vector(vector: Vector, factor: RationalLike) -> Vector:
    factor_value = to_fraction(factor)
    return tuple(component * factor_value for component in vector)


def rref(matrix: Matrix | Sequence[Sequence[RationalLike]]) -> tuple[Matrix, tuple[int, ...]]:
    """Compute reduced row echelon form and pivot column indices.

    The implementation is deliberately small and exact.  It is used for rank,
    row-space bases, and exact linear-system solving.
    """
    a = [list(row) for row in as_matrix(matrix)]
    row_count = len(a)
    column_count = len(a[0])
    pivots: list[int] = []
    pivot_row = 0

    for column in range(column_count):
        candidate = next(
            (row_index for row_index in range(pivot_row, row_count) if a[row_index][column] != 0),
            None,
        )
        if candidate is None:
            continue

        a[pivot_row], a[candidate] = a[candidate], a[pivot_row]
        pivot_value = a[pivot_row][column]
        a[pivot_row] = [component / pivot_value for component in a[pivot_row]]

        for row_index in range(row_count):
            if row_index == pivot_row or a[row_index][column] == 0:
                continue
            factor = a[row_index][column]
            a[row_index] = [
                current - factor * pivot_component
                for current, pivot_component in zip(a[row_index], a[pivot_row])
            ]

        pivots.append(column)
        pivot_row += 1
        if pivot_row == row_count:
            break

    return tuple(tuple(row) for row in a), tuple(pivots)


def row_space_basis(matrix: Matrix | Sequence[Sequence[RationalLike]]) -> Vector:
    """Return an independent basis of the row space."""
    reduced, pivots = rref(matrix)
    return reduced[: len(pivots)]


def solve_row_combination(
    matrix: Matrix | Sequence[Sequence[RationalLike]] | None,
    target: Vector | Sequence[RationalLike],
) -> Vector | None:
    """Find coefficients ``c`` such that ``c @ matrix == target``.

    Returns a canonical solution with all free variables set to zero, or
    ``None`` when the target is not in the row space.  A zero coefficient tuple
    is returned for the zero target when an empty device row set can produce
    it.
    """
    target_vector = as_vector(target, "target")

    if matrix is None or len(matrix) == 0:
        if all(component == 0 for component in target_vector):
            return ()
        return None

    device_matrix = as_matrix(matrix, "device matrix", width=len(target_vector))
    row_count = len(device_matrix)
    column_count = len(target_vector)

    # c @ A = target  <=>  A^T @ c = target.  Augment the transposed system.
    augmented = [
        [device_matrix[row_index][column_index] for row_index in range(row_count)]
        + [target_vector[column_index]]
        for column_index in range(column_count)
    ]
    reduced, pivots = rref(augmented)

    coefficients = [Fraction(0) for _ in range(row_count)]
    coefficient_columns = row_count

    for row in reduced:
        coefficient_part = row[:coefficient_columns]
        right_hand_side = row[coefficient_columns]
        if all(component == 0 for component in coefficient_part) and right_hand_side != 0:
            return None

    for row, pivot_column in zip(reduced, pivots):
        if pivot_column < coefficient_columns:
            # Free coefficient variables are left at zero.
            coefficients[pivot_column] = row[coefficient_columns]

    return tuple(coefficients)


def is_in_row_space(
    vector: Vector | Sequence[RationalLike],
    space_matrix: Matrix | Sequence[Sequence[RationalLike]],
) -> bool:
    """Return whether ``vector`` is a rational linear combination of rows."""
    return solve_row_combination(space_matrix, vector) is not None


def null_space_basis(
    matrix: Matrix | Sequence[Sequence[RationalLike]],
) -> tuple[Vector, ...]:
    """Return a basis of ``{x : matrix @ x == 0}``.

    This is also the orthogonal complement of the matrix's row space under the
    standard rational dot product.
    """
    reduced, pivots = rref(matrix)
    column_count = len(reduced[0])
    pivot_set = set(pivots)
    free_columns = [column for column in range(column_count) if column not in pivot_set]

    basis: list[Vector] = []
    for free_column in free_columns:
        vector = [Fraction(0) for _ in range(column_count)]
        vector[free_column] = Fraction(1)
        for row, pivot_column in zip(reduced, pivots):
            vector[pivot_column] = -row[free_column]
        basis.append(tuple(vector))
    return tuple(basis)


def orthogonal_obstruction(
    vector: Vector | Sequence[RationalLike],
    space_matrix: Matrix | Sequence[Sequence[RationalLike]],
) -> tuple[tuple[Vector, ...], Vector | None, Fraction | None]:
    """Return row-space orthogonal evidence for non-membership.

    The first result is a basis of ``row_space(space_matrix)^\\perp``.  The
    second is a basis vector having a nonzero dot product with ``vector`` (a
    concrete linear witness), and the third is that exact dot product.  If the
    vector belongs to the space, the witness and pairing are ``None``.
    """
    target = as_vector(vector, "vector")
    basis = null_space_basis(space_matrix)
    for witness in basis:
        pairing = dot(target, witness)
        if pairing != 0:
            return basis, witness, pairing
    return basis, None, None


def row_space_contains(
    candidate_rows: Matrix | Sequence[Sequence[RationalLike]],
    space_matrix: Matrix | Sequence[Sequence[RationalLike]],
) -> tuple[bool, Vector | None]:
    """Check every candidate row against one span.

    Returns ``(True, None)`` when all rows are contained; otherwise returns
    ``(False, first_offending_vector)``.
    """
    for candidate in as_matrix(candidate_rows, "candidate rows"):
        if not is_in_row_space(candidate, space_matrix):
            return False, candidate
    return True, None
