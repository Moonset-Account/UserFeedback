"""Exact rational linear constraint solving for at most eight parameters.

The solver uses Fourier-Motzkin elimination with :class:`fractions.Fraction`.
It supports weak and strict variable bounds, returns exact projections for
every parameter, constructs feasible assignments, and produces two genuinely
different witnesses for non-unique parameters.  No floating-point arithmetic
or third-party solver is used.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterable, Mapping, Sequence


class SolverError(RuntimeError):
    """Raised when the exact solver cannot construct a promised assignment."""


class SolverInfeasible(SolverError):
    """Raised when a fixed-value assignment is requested for an infeasible system."""


UNIQUE = "unique"
INFEASIBLE = "infeasible"
MULTIPLE = "multiple"


@dataclass(frozen=True)
class LinearConstraint:
    """A linear inequality ``sum(coeffs[i] * x[i]) <= rhs``.

    When ``strict`` is true the relation is ``<`` rather than ``<=``.
    """

    coeffs: tuple[Fraction, ...]
    rhs: Fraction
    strict: bool = False
    origin: str | None = None


@dataclass(frozen=True)
class Projection:
    """Exact feasible interval for one variable after eliminating others."""

    lower: Fraction | None = None
    lower_strict: bool = False
    upper: Fraction | None = None
    upper_strict: bool = False

    @property
    def is_unique(self) -> bool:
        return (
            self.lower is not None
            and self.upper is not None
            and self.lower == self.upper
            and not self.lower_strict
            and not self.upper_strict
        )

    @property
    def unique_value(self) -> Fraction | None:
        return self.lower if self.is_unique else None

    def contains(self, value: Fraction) -> bool:
        if self.lower is not None:
            if self.lower_strict:
                if value <= self.lower:
                    return False
            elif value < self.lower:
                return False
        if self.upper is not None:
            if self.upper_strict:
                if value >= self.upper:
                    return False
            elif value > self.upper:
                return False
        return True


@dataclass(frozen=True)
class TwoValueWitness:
    parameter_index: int
    first_value: Fraction
    second_value: Fraction
    first_assignment: dict[int, Fraction]
    second_assignment: dict[int, Fraction]

    def differing_indices(self) -> tuple[int, ...]:
        return tuple(
            i
            for i, (a, b) in enumerate(
                zip(self.first_assignment.values(), self.second_assignment.values())
            )
            if a != b
        )


@dataclass
class Analysis:
    feasible: bool
    projections: dict[int, Projection] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    values: dict[int, Fraction] = field(default_factory=dict)
    witnesses: dict[int, TwoValueWitness] = field(default_factory=dict)


@dataclass(frozen=True)
class _Stage:
    variable: int
    constraints: tuple[LinearConstraint, ...]


@dataclass
class _FMResult:
    feasible: bool
    final: list[LinearConstraint]
    stages: tuple[_Stage, ...]
    order: tuple[int, ...]


def canonicalize(constraint: LinearConstraint, n: int) -> LinearConstraint:
    """Clear denominators and divide by the common integer divisor."""
    if len(constraint.coeffs) != n:
        raise SolverError(f"expected {n} coefficients, got {len(constraint.coeffs)}")
    coeffs = tuple(Fraction(c) for c in constraint.coeffs)
    rhs = Fraction(constraint.rhs)

    denominators = [c.denominator for c in coeffs if c != 0]
    denominators.append(rhs.denominator)
    scale = 1
    for denominator in denominators:
        scale = math.lcm(scale, denominator)

    integers = [int(c * scale) for c in coeffs] + [int(rhs * scale)]
    common = 0
    for value in integers:
        common = math.gcd(common, abs(value))
    if common > 1:
        integers = [value // common for value in integers]

    return LinearConstraint(
        coeffs=tuple(Fraction(value) for value in integers[:n]),
        rhs=Fraction(integers[n]),
        strict=constraint.strict,
        origin=constraint.origin,
    )


def _normalize(constraints: Iterable[LinearConstraint], n: int) -> list[LinearConstraint]:
    unique: dict[tuple[tuple[Fraction, ...], Fraction, bool], LinearConstraint] = {}
    for constraint in constraints:
        canonical = canonicalize(constraint, n)
        if _is_true_zero(canonical):
            continue
        key = (canonical.coeffs, canonical.rhs, canonical.strict)
        if key not in unique:
            unique[key] = canonical
    return list(unique.values())


def _is_contradiction(constraint: LinearConstraint) -> bool:
    if any(coeff != 0 for coeff in constraint.coeffs):
        return False
    if constraint.strict:
        # 0 < rhs is false when rhs <= 0.
        return constraint.rhs <= 0
    # 0 <= rhs is false when rhs < 0.
    return constraint.rhs < 0


def _is_true_zero(constraint: LinearConstraint) -> bool:
    if any(coeff != 0 for coeff in constraint.coeffs):
        return False
    if constraint.strict:
        return constraint.rhs > 0
    return constraint.rhs >= 0


def _eliminate_variable(
    constraints: Sequence[LinearConstraint], variable: int, n: int
) -> list[LinearConstraint]:
    zero: list[LinearConstraint] = []
    positive: list[LinearConstraint] = []
    negative: list[LinearConstraint] = []

    for constraint in constraints:
        coefficient = constraint.coeffs[variable]
        if coefficient == 0:
            zero.append(constraint)
        elif coefficient > 0:
            positive.append(constraint)
        else:
            negative.append(constraint)

    generated: list[LinearConstraint] = list(zero)

    # For L: a_L x + ... <= c_L with a_L < 0 and U: a_U x + ... <= c_U with
    # a_U > 0, combine q*L + p*U where p=-a_L and q=a_U.  The x coefficient
    # cancels and the resulting inequality is the exact elimination result.
    for lower in negative:
        p = -lower.coeffs[variable]
        for upper in positive:
            q = upper.coeffs[variable]
            coeffs = tuple(
                q * lower.coeffs[j] + p * upper.coeffs[j] for j in range(n)
            )
            rhs = q * lower.rhs + p * upper.rhs
            generated.append(
                LinearConstraint(
                    coeffs=coeffs,
                    rhs=rhs,
                    strict=lower.strict or upper.strict,
                )
            )
    return generated


def _choose_elimination_order(
    current: Sequence[LinearConstraint], n: int, exclude: set[int]
) -> list[int]:
    """Choose a static greedy order from initial pair-count costs.

    Simulating elimination to adapt the order would duplicate the full FM
    run; the initial ``positive * negative`` cost is a useful small-system
    heuristic and keeps the common eight-parameter case fast.
    """
    remaining = {i for i in range(n) if i not in exclude}
    order: list[int] = []
    while remaining:
        best_variable = min(
            sorted(remaining),
            key=lambda k: _elimination_cost(current, k),
        )
        order.append(best_variable)
        remaining.remove(best_variable)
    return order


def _elimination_cost(current: Sequence[LinearConstraint], variable: int) -> tuple[int, int, int]:
    positive = negative = nonzero = 0
    for constraint in current:
        coefficient = constraint.coeffs[variable]
        if coefficient > 0:
            positive += 1
        elif coefficient < 0:
            negative += 1
        if coefficient != 0:
            nonzero += 1
    # Pair count is the dominant source of Fourier-Motzkin growth.
    return positive * negative, positive + negative, nonzero


def fm_run(
    constraints: Sequence[LinearConstraint],
    n: int,
    exclude: Iterable[int] = (),
    order: Sequence[int] | None = None,
) -> _FMResult:
    """Run Fourier-Motzkin elimination and retain reconstruction stages."""
    excluded = set(exclude)
    current = _normalize(constraints, n)
    stages: list[_Stage] = []

    if any(_is_contradiction(c) for c in current):
        return _FMResult(False, current, (), ())

    if order is None:
        order_tuple = tuple(_choose_elimination_order(current, n, excluded))
    else:
        order_tuple = tuple(order)
        if set(order_tuple) != {i for i in range(n) if i not in excluded}:
            raise SolverError("elimination order must eliminate exactly the non-excluded variables")

    for variable in order_tuple:
        stages.append(_Stage(variable, tuple(current)))
        current = _normalize(_eliminate_variable(current, variable, n), n)
        if any(_is_contradiction(c) for c in current):
            return _FMResult(False, current, tuple(stages), order_tuple)

    return _FMResult(True, current, tuple(stages), order_tuple)


def is_feasible(constraints: Sequence[LinearConstraint], n: int) -> bool:
    return fm_run(constraints, n).feasible


def project_parameter(
    constraints: Sequence[LinearConstraint], n: int, target: int
) -> Projection | None:
    """Return the exact feasible interval of ``target``.

    ``None`` means the whole system is infeasible.
    """
    result = fm_run(constraints, n, exclude={target})
    if not result.feasible:
        return None

    lower: Fraction | None = None
    lower_strict = False
    upper: Fraction | None = None
    upper_strict = False

    for constraint in result.final:
        nonzero = [j for j, coefficient in enumerate(constraint.coeffs) if coefficient != 0]
        if not nonzero:
            continue
        if len(nonzero) != 1 or nonzero[0] != target:
            # FM has eliminated every other variable; reaching here means an
            # internal invariant failed rather than a user problem.
            raise SolverError("Fourier-Motzkin projection left an unexpected variable")

        coefficient = constraint.coeffs[target]
        endpoint = constraint.rhs / coefficient
        if coefficient > 0:
            # x <= endpoint.
            if upper is None or endpoint < upper:
                upper = endpoint
                upper_strict = constraint.strict
            elif endpoint == upper and constraint.strict:
                upper_strict = True
        else:
            # coefficient < 0: x >= rhs / coefficient.
            if lower is None or endpoint > lower:
                lower = endpoint
                lower_strict = constraint.strict
            elif endpoint == lower and constraint.strict:
                lower_strict = True

    projection = Projection(lower, lower_strict, upper, upper_strict)
    if lower is not None and upper is not None:
        if lower > upper:
            return None
        if lower == upper and (lower_strict or upper_strict):
            return None
    return projection


def _choose_value(
    lower: Fraction | None,
    lower_strict: bool,
    upper: Fraction | None,
    upper_strict: bool,
) -> Fraction:
    if lower is not None and upper is not None:
        if lower > upper or (lower == upper and (lower_strict or upper_strict)):
            raise SolverInfeasible("no rational value satisfies the projected bounds")
        if lower < upper:
            return (lower + upper) / 2
        return lower
    if lower is not None:
        return lower + (Fraction(1) if lower_strict else Fraction(0))
    if upper is not None:
        return upper - (Fraction(1) if upper_strict else Fraction(0))
    return Fraction(0)


def find_assignment(
    constraints: Sequence[LinearConstraint],
    n: int,
    fixed: Mapping[int, Fraction] | None = None,
) -> dict[int, Fraction]:
    """Construct one exact feasible assignment, optionally fixing variables."""
    augmented = list(constraints)
    if fixed:
        for index, value in fixed.items():
            value = Fraction(value)
            positive = [Fraction(0)] * n
            negative = [Fraction(0)] * n
            positive[index] = Fraction(1)
            negative[index] = Fraction(-1)
            augmented.append(LinearConstraint(tuple(positive), value, False))
            augmented.append(LinearConstraint(tuple(negative), -value, False))

    result = fm_run(augmented, n)
    if not result.feasible:
        raise SolverInfeasible("constraint system is infeasible")

    assignment: list[Fraction | None] = [None] * n

    for stage in reversed(result.stages):
        variable = stage.variable
        lower: Fraction | None = None
        lower_strict = False
        upper: Fraction | None = None
        upper_strict = False

        for constraint in stage.constraints:
            known = Fraction(0)
            for index, coefficient in enumerate(constraint.coeffs):
                value = assignment[index]
                if value is not None:
                    known += coefficient * value
            remaining_rhs = constraint.rhs - known
            coefficient = constraint.coeffs[variable]

            if coefficient == 0:
                if constraint.strict:
                    if remaining_rhs <= 0:
                        raise SolverError("back-substitution violated a strict zero constraint")
                elif remaining_rhs < 0:
                    raise SolverError("back-substitution violated a zero constraint")
                continue

            if coefficient > 0:
                endpoint = remaining_rhs / coefficient
                if upper is None or endpoint < upper:
                    upper = endpoint
                    upper_strict = constraint.strict
                elif endpoint == upper and constraint.strict:
                    upper_strict = True
            else:
                endpoint = remaining_rhs / coefficient
                if lower is None or endpoint > lower:
                    lower = endpoint
                    lower_strict = constraint.strict
                elif endpoint == lower and constraint.strict:
                    lower_strict = True

        assignment[variable] = _choose_value(
            lower, lower_strict, upper, upper_strict
        )

    if any(value is None for value in assignment):
        raise SolverError("back-substitution did not assign every variable")

    complete = {i: assignment[i] for i in range(n)}  # type: ignore[dict-item]

    # Defensive verification against the original constraints.
    for constraint in constraints:
        total = sum(
            (constraint.coeffs[i] * complete[i] for i in range(n)),
            Fraction(0),
        )
        if constraint.strict:
            if not total < constraint.rhs:
                raise SolverError("constructed assignment violates a strict constraint")
        elif total > constraint.rhs:
            raise SolverError("constructed assignment violates a constraint")

    return complete


def two_value_witness(
    constraints: Sequence[LinearConstraint],
    n: int,
    target: int,
    projection: Projection | None = None,
) -> TwoValueWitness:
    """Build two feasible assignments with different values for ``target``."""
    proj = projection if projection is not None else project_parameter(constraints, n, target)
    if proj is None or proj.is_unique:
        raise SolverError("target parameter is unique and cannot have a two-value witness")

    if proj.lower is not None and proj.upper is not None and proj.lower < proj.upper:
        width = proj.upper - proj.lower
        first_value = proj.lower + width / 3
        second_value = proj.lower + 2 * width / 3
    elif proj.lower is not None:
        first_value = proj.lower + Fraction(1)
        second_value = proj.lower + Fraction(2)
    elif proj.upper is not None:
        first_value = proj.upper - Fraction(2)
        second_value = proj.upper - Fraction(1)
    else:
        first_value = Fraction(0)
        second_value = Fraction(1)

    first = find_assignment(constraints, n, {target: first_value})
    second = find_assignment(constraints, n, {target: second_value})
    if first[target] == second[target]:
        raise SolverError("witness values for target are equal")
    return TwoValueWitness(target, first_value, second_value, first, second)


def analyze(constraints: Sequence[LinearConstraint], n: int) -> Analysis:
    """Classify the complete feasible set and every projected parameter."""
    if not is_feasible(constraints, n):
        return Analysis(feasible=False)

    analysis = Analysis(feasible=True)
    for index in range(n):
        projection = project_parameter(constraints, n, index)
        if projection is None:
            # The initial feasibility check and projection should agree.
            return Analysis(feasible=False)
        analysis.projections[index] = projection
        if projection.is_unique:
            analysis.statuses[index] = UNIQUE
            analysis.values[index] = projection.unique_value  # type: ignore[assignment]
        else:
            analysis.statuses[index] = MULTIPLE
            analysis.witnesses[index] = two_value_witness(
                constraints, n, index, projection
            )

    return analysis
