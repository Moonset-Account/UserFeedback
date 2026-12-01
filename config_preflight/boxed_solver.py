"""Exact solvers for the configuration domain's equality + box constraints.

The release specification expresses linear equations over at most eight
parameters and interval restrictions on individual parameters.  The primary
path reduces equalities with exact Gauss-Jordan elimination and enumerates
vertices of the resulting bounded box intersection.  A Fourier-Motzkin path is
retained for one-sided/unbounded or strict-bound cases.

All results are mapped back to the original parameter indices.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations
from typing import Sequence

from .solver import (
    MULTIPLE,
    UNIQUE,
    LinearConstraint,
    Projection,
    TwoValueWitness,
    is_feasible,
    project_parameter,
    two_value_witness,
)


@dataclass(frozen=True)
class BoxBound:
    variable: int
    endpoint: Fraction
    inclusive: bool
    direction: str  # "lower" or "upper"


@dataclass
class RREFResult:
    feasible: bool
    pivot_columns: tuple[int, ...] = ()
    free_columns: tuple[int, ...] = ()
    affine_const: tuple[Fraction, ...] = ()
    # affine_coeffs[j][k] is coefficient of free_columns[k] in x_j.
    affine_coeffs: tuple[tuple[Fraction, ...], ...] = ()


@dataclass
class BoxedAnalysis:
    feasible: bool
    statuses: dict[int, str] = field(default_factory=dict)
    values: dict[int, Fraction] = field(default_factory=dict)
    projections: dict[int, Projection] = field(default_factory=dict)
    witnesses: dict[int, TwoValueWitness] = field(default_factory=dict)


def gauss_jordan(
    rows: Sequence[tuple[tuple[Fraction, ...], Fraction]], n: int
) -> RREFResult:
    """Return RREF and affine expressions for every original variable."""
    matrix: list[list[Fraction]] = [
        [Fraction(value) for value in coefficients] + [Fraction(rhs)]
        for coefficients, rhs in rows
    ]
    pivot_columns: list[int] = []
    pivot_row_by_column: dict[int, int] = {}
    row_count = len(matrix)
    current_row = 0

    for column in range(n):
        pivot = next(
            (row for row in range(current_row, row_count) if matrix[row][column] != 0),
            None,
        )
        if pivot is None:
            continue

        matrix[current_row], matrix[pivot] = matrix[pivot], matrix[current_row]
        pivot_value = matrix[current_row][column]
        matrix[current_row] = [value / pivot_value for value in matrix[current_row]]

        for row in range(row_count):
            if row == current_row:
                continue
            factor = matrix[row][column]
            if factor != 0:
                matrix[row] = [
                    matrix[row][j] - factor * matrix[current_row][j]
                    for j in range(n + 1)
                ]

        pivot_columns.append(column)
        pivot_row_by_column[column] = current_row
        current_row += 1
        if current_row == row_count:
            break

    for row in matrix:
        if all(value == 0 for value in row[:n]) and row[n] != 0:
            return RREFResult(feasible=False)

    pivot_set = set(pivot_columns)
    free_columns = tuple(column for column in range(n) if column not in pivot_set)
    d = len(free_columns)

    affine_const: list[Fraction] = []
    affine_coeffs: list[tuple[Fraction, ...]] = []
    for variable in range(n):
        if variable in pivot_set:
            row = matrix[pivot_row_by_column[variable]]
            const = row[n]
            coeffs = tuple(-row[free_column] for free_column in free_columns)
        else:
            free_position = free_columns.index(variable)
            const = Fraction(0)
            coeffs = tuple(
                Fraction(1) if k == free_position else Fraction(0) for k in range(d)
            )
        affine_const.append(const)
        affine_coeffs.append(coeffs)

    return RREFResult(
        feasible=True,
        pivot_columns=tuple(pivot_columns),
        free_columns=free_columns,
        affine_const=tuple(affine_const),
        affine_coeffs=tuple(affine_coeffs),
    )


def reduced_bound_constraints(rref: RREFResult, bounds: Sequence[BoxBound]) -> list[LinearConstraint]:
    """Translate original parameter bounds into inequalities on free vars."""
    d = len(rref.free_columns)
    constraints: list[LinearConstraint] = []

    for bound in bounds:
        variable = bound.variable
        const = rref.affine_const[variable]
        coefficients = rref.affine_coeffs[variable]
        strict = not bound.inclusive

        if bound.direction == "lower":
            # x_j = const + c·z >= endpoint
            # <=> (-c)·z <= const - endpoint.
            coeffs = tuple(-coefficient for coefficient in coefficients)
            rhs = const - bound.endpoint
        elif bound.direction == "upper":
            # const + c·z <= endpoint
            coeffs = coefficients
            rhs = bound.endpoint - const
        else:
            raise ValueError(f"unknown bound direction {bound.direction!r}")

        if len(coeffs) != d:
            raise RuntimeError("internal bound transformation has wrong free-variable count")
        constraints.append(LinearConstraint(coeffs=coeffs, rhs=rhs, strict=strict))

    return constraints


def _has_complete_inclusive_box(n: int, bounds: Sequence[BoxBound]) -> bool:
    has_lower = {bound.variable for bound in bounds if bound.direction == "lower"}
    has_upper = {bound.variable for bound in bounds if bound.direction == "upper"}
    return n == 0 or (
        len(has_lower) == n
        and len(has_upper) == n
        and all(bound.inclusive for bound in bounds)
    )


def boxed_feasible(
    n: int,
    equality_rows: Sequence[tuple[tuple[Fraction, ...], Fraction]],
    bounds: Sequence[BoxBound],
) -> bool:
    rref = gauss_jordan(equality_rows, n)
    if not rref.feasible:
        return False
    if _has_complete_inclusive_box(n, bounds):
        # Vertex enumeration is the fast exact oracle for the common bounded
        # configuration case; its internal fallback handles edge cases.
        return _analyze_bounded_vertices(rref, n, bounds).feasible
    reduced = reduced_bound_constraints(rref, bounds)
    return is_feasible(reduced, len(rref.free_columns))


def _map_z(
    z: Sequence[Fraction], rref: RREFResult, n: int
) -> dict[int, Fraction]:
    return {
        variable: (
            rref.affine_const[variable]
            + sum(
                rref.affine_coeffs[variable][k] * z[k]
                for k in range(len(rref.free_columns))
            )
        )
        for variable in range(n)
    }


def _solve_square(
    rows: Sequence[Sequence[Fraction]], rhs: Sequence[Fraction]
) -> list[Fraction] | None:
    """Exact Gauss-Jordan solve; return None for a singular system."""
    d = len(rhs)
    matrix = [
        [Fraction(rows[i][j]) for j in range(d)] + [Fraction(rhs[i])]
        for i in range(d)
    ]
    for column in range(d):
        pivot = next(
            (row for row in range(column, d) if matrix[row][column] != 0),
            None,
        )
        if pivot is None:
            return None
        matrix[column], matrix[pivot] = matrix[pivot], matrix[column]
        scale = matrix[column][column]
        matrix[column] = [value / scale for value in matrix[column]]
        for row in range(d):
            if row == column:
                continue
            factor = matrix[row][column]
            if factor:
                matrix[row] = [
                    matrix[row][j] - factor * matrix[column][j]
                    for j in range(d + 1)
                ]
    return [matrix[i][d] for i in range(d)]


def _satisfies_all(z: Sequence[Fraction], constraints: Sequence[LinearConstraint]) -> bool:
    for constraint in constraints:
        total = sum(
            (constraint.coeffs[k] * z[k] for k in range(len(z))),
            Fraction(0),
        )
        if constraint.strict:
            if not total < constraint.rhs:
                return False
        elif total > constraint.rhs:
            return False
    return True


def _analyze_bounded_vertices(
    rref: RREFResult, n: int, bounds: Sequence[BoxBound]
) -> BoxedAnalysis:
    """Enumerate vertices when every original parameter has inclusive bounds."""
    d = len(rref.free_columns)
    reduced = reduced_bound_constraints(rref, bounds)

    if d == 0:
        if not _satisfies_all((), reduced):
            return BoxedAnalysis(feasible=False)
        assignment = _map_z((), rref, n)
        result = BoxedAnalysis(feasible=True)
        for variable, value in assignment.items():
            result.statuses[variable] = UNIQUE
            result.values[variable] = value
            result.projections[variable] = Projection(value, False, value, False)
        return result

    vertices_z: set[tuple[Fraction, ...]] = set()
    constraint_count = len(reduced)

    # A vertex of a d-dimensional polyhedron has d independent active bound
    # constraints.  n <= 8 and there are at most 2n endpoints, so this is small.
    for active_indices in combinations(range(constraint_count), d):
        matrix_rows = [reduced[i].coeffs for i in active_indices]
        matrix_rhs = [reduced[i].rhs for i in active_indices]
        solution = _solve_square(matrix_rows, matrix_rhs)
        if solution is None:
            continue
        z_tuple = tuple(solution)
        if _satisfies_all(z_tuple, reduced):
            vertices_z.add(z_tuple)

    if not vertices_z:
        # Defensive fallback for an unexpected lower-dimensional/edge case.
        if not is_feasible(reduced, d):
            return BoxedAnalysis(feasible=False)
        return _analyze_fourier_motzkin(rref, n, bounds, reduced)

    vertices_x = [_map_z(z, rref, n) for z in vertices_z]
    result = BoxedAnalysis(feasible=True)

    for variable in range(n):
        values = [assignment[variable] for assignment in vertices_x]
        low = min(values)
        high = max(values)
        projection = Projection(low, False, high, False)
        result.projections[variable] = projection

        if low == high:
            result.statuses[variable] = UNIQUE
            result.values[variable] = low
        else:
            result.statuses[variable] = MULTIPLE
            first_assignment = next(a for a in vertices_x if a[variable] == low)
            second_assignment = next(a for a in vertices_x if a[variable] == high)
            result.witnesses[variable] = TwoValueWitness(
                parameter_index=variable,
                first_value=low,
                second_value=high,
                first_assignment=dict(first_assignment),
                second_assignment=dict(second_assignment),
            )

    return result


def _map_augmented_assignment(
    assignment: dict[int, Fraction], rref: RREFResult, n: int, d: int
) -> dict[int, Fraction]:
    original: dict[int, Fraction] = {}
    for variable in range(n):
        value = rref.affine_const[variable]
        for k in range(d):
            value += rref.affine_coeffs[variable][k] * assignment[k]
        original[variable] = value
    return original


def _analyze_fourier_motzkin(
    rref: RREFResult,
    n: int,
    bounds: Sequence[BoxBound],
    reduced: list[LinearConstraint] | None = None,
) -> BoxedAnalysis:
    """Projection/witness path for unbounded or strict-bound systems."""
    d = len(rref.free_columns)
    if reduced is None:
        reduced = reduced_bound_constraints(rref, bounds)
    if not is_feasible(reduced, d):
        return BoxedAnalysis(feasible=False)

    padded_reduced = [
        LinearConstraint(
            coeffs=constraint.coeffs + (Fraction(0),),
            rhs=constraint.rhs,
            strict=constraint.strict,
            origin=constraint.origin,
        )
        for constraint in reduced
    ]

    result = BoxedAnalysis(feasible=True)

    for variable in range(n):
        const = rref.affine_const[variable]
        coefficients = rref.affine_coeffs[variable]

        augmented = list(padded_reduced)
        target_coeffs = [Fraction(0)] * (d + 1)
        target_coeffs[d] = Fraction(1)
        for k, coefficient in enumerate(coefficients):
            target_coeffs[k] = -coefficient
        equality_vector = tuple(target_coeffs)
        augmented.append(LinearConstraint(equality_vector, const, False))
        augmented.append(
            LinearConstraint(tuple(-value for value in equality_vector), -const, False)
        )

        projection = project_parameter(augmented, d + 1, d)
        if projection is None:
            return BoxedAnalysis(feasible=False)
        result.projections[variable] = projection

        if projection.is_unique:
            result.statuses[variable] = UNIQUE
            result.values[variable] = projection.unique_value  # type: ignore[assignment]
            continue

        result.statuses[variable] = MULTIPLE
        raw_witness = two_value_witness(augmented, d + 1, d, projection)
        first_original = _map_augmented_assignment(
            raw_witness.first_assignment, rref, n, d
        )
        second_original = _map_augmented_assignment(
            raw_witness.second_assignment, rref, n, d
        )
        result.witnesses[variable] = TwoValueWitness(
            parameter_index=variable,
            first_value=raw_witness.first_value,
            second_value=raw_witness.second_value,
            first_assignment=first_original,
            second_assignment=second_original,
        )

    return result


def analyze_boxed_system(
    n: int,
    equality_rows: Sequence[tuple[tuple[Fraction, ...], Fraction]],
    bounds: Sequence[BoxBound],
) -> BoxedAnalysis:
    """Classify every original parameter and build original-space witnesses."""
    rref = gauss_jordan(equality_rows, n)
    if not rref.feasible:
        return BoxedAnalysis(feasible=False)

    if _has_complete_inclusive_box(n, bounds):
        return _analyze_bounded_vertices(rref, n, bounds)
    return _analyze_fourier_motzkin(rref, n, bounds)
