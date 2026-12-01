"""GF(2) (binary field) linear-algebra helpers for the recovery planner.

An XOR equation over the original segments is represented as a non-negative
integer bitmask: bit ``j`` is the coefficient of original segment ``j``.
XOR of equations is integer XOR of masks; the GF(2) dot product of two
masks is the parity of ``a & b``.

The module is intentionally dependency-free: it only uses the Python
standard library and arbitrary-precision integers as compact bit vectors.
"""

from __future__ import annotations

from collections.abc import Sequence


def dot(a: int, b: int) -> int:
    """GF(2) inner product (parity of the number of common set bits)."""
    return (a & b).bit_count() & 1


def xor_masks(masks: Sequence[int]) -> int:
    """XOR (sum over GF(2)) of a sequence of coefficient masks."""
    result = 0
    for mask in masks:
        result ^= mask
    return result


def combination_over_rows(target: int, rows: Sequence[int]) -> int | None:
    """Find coefficients ``c`` over ``rows`` such that ``target == XOR_i c_i rows[i]``.

    Returns a coefficient bitmask ``c`` where bit ``i`` is 1 iff ``rows[i]``
    participates. Returns ``None`` when ``target`` is not in the GF(2) span
    of ``rows``.

    The elimination tracks, for every pivot row, which input rows XOR to it,
    so the final reduction of ``target`` directly yields coefficients over
    the *original* input rows (not over the elimination basis).
    """
    # pivot bit -> (reduced equation vector, combo mask over input rows)
    basis: dict[int, tuple[int, int]] = {}

    for i, vec in enumerate(rows):
        current = vec
        combo = 1 << i
        while current:
            pivot = current.bit_length() - 1
            entry = basis.get(pivot)
            if entry is None:
                basis[pivot] = (current, combo)
                break
            basis_vec, basis_combo = entry
            current ^= basis_vec
            combo ^= basis_combo
        # If ``current`` becomes 0 the row is linearly dependent; nothing is
        # stored and its dependency is simply unused.

    target_vec = target
    coefficients = 0
    while target_vec:
        pivot = target_vec.bit_length() - 1
        entry = basis.get(pivot)
        if entry is None:
            return None
        basis_vec, basis_combo = entry
        target_vec ^= basis_vec
        coefficients ^= basis_combo

    return coefficients if target_vec == 0 else None


def solve_gf2_system(
    equations: Sequence[tuple[int, int]], n_vars: int
) -> int | None:
    """Solve ``A · d = b`` over GF(2) for ``d``.

    Each equation is ``(coefficient_mask, rhs_bit)``; coefficient bit ``j``
    multiplies variable ``j`` for ``0 <= j < n_vars``.

    Returns one solution mask for ``d`` (free variables are assigned 0 and
    pivot variables are back-derived from the reduced right-hand sides), or
    ``None`` if the system is inconsistent (a row ``0 = 1``).
    """
    matrix: list[list[int]] = [[mask, rhs & 1] for mask, rhs in equations]
    pivot_row_for_col: dict[int, int] = {}
    next_row = 0

    for col in range(n_vars):
        selected = -1
        for i in range(next_row, len(matrix)):
            if (matrix[i][0] >> col) & 1:
                selected = i
                break
        if selected < 0:
            continue

        matrix[next_row], matrix[selected] = matrix[selected], matrix[next_row]
        pivot_mask, pivot_rhs = matrix[next_row]

        # Full elimination of this pivot column from every other row.
        for i in range(len(matrix)):
            if i == next_row:
                continue
            row_mask, row_rhs = matrix[i]
            if (row_mask >> col) & 1:
                matrix[i] = [row_mask ^ pivot_mask, row_rhs ^ pivot_rhs]

        pivot_row_for_col[col] = next_row
        next_row += 1
        if next_row == len(matrix):
            break

    for row_mask, rhs in matrix:
        if row_mask == 0 and rhs == 1:
            return None

    solution = 0
    for col, row_index in pivot_row_for_col.items():
        _, rhs = matrix[row_index]
        # Every other pivot column has been eliminated from this row and all
        # free variables are set to 0, so the pivot variable equals rhs.
        if rhs:
            solution |= 1 << col
    return solution


def nullspace_witness(
    equation_rows: Sequence[int], target: int, n_vars: int
) -> int | None:
    """Return ``d`` with ``E·d = 0`` and ``target·d = 1``.

    Such a ``d`` exists exactly when ``target`` is outside the row span of
    ``equation_rows``: it is the ambiguity direction that leaves every known
    equation unchanged while flipping the target combination.
    """
    equations: list[tuple[int, int]] = [(row, 0) for row in equation_rows]
    equations.append((target, 1))
    return solve_gf2_system(equations, n_vars)
