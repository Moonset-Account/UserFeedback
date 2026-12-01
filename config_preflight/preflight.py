"""Release preflight orchestration: switch combinations, solving and gates."""

from __future__ import annotations

from itertools import product
from fractions import Fraction
from typing import Any, Mapping

from .boxed_solver import BoxBound, analyze_boxed_system, boxed_feasible
from .model import ConfigSpec, EquationSpec, RangeSpec
from .report import (
    CombinationReport,
    PreflightReport,
    ServiceReport,
    equation_core_dict,
    fraction_text,
    range_core_dict,
    witness_to_dict,
)
from .solver import (
    INFEASIBLE,
    MULTIPLE,
    UNIQUE,
    LinearConstraint,
)


def build_inequalities(
    spec: ConfigSpec,
    equations: tuple[EquationSpec, ...] | list[EquationSpec],
    ranges: tuple[RangeSpec, ...] | list[RangeSpec],
) -> list[LinearConstraint]:
    """Convert normalized equations and ranges into solver inequalities."""
    names = spec.parameter_names
    index = {name: i for i, name in enumerate(names)}
    n = len(names)
    constraints: list[LinearConstraint] = []

    for equation in equations:
        vector = [Fraction(0)] * n
        for name, coefficient in equation.coeffs:
            vector[index[name]] = coefficient
        positive = tuple(vector)
        negative = tuple(-value for value in vector)
        constraints.append(LinearConstraint(positive, equation.rhs, False, equation.id))
        constraints.append(LinearConstraint(negative, -equation.rhs, False, equation.id))

    for range_spec in ranges:
        i = index[range_spec.parameter]
        if range_spec.lower is not None:
            vector = [Fraction(0)] * n
            vector[i] = Fraction(-1)
            # -x <= -lower; strict when the lower endpoint is excluded.
            constraints.append(
                LinearConstraint(
                    tuple(vector),
                    -range_spec.lower,
                    strict=not range_spec.lower_inclusive,
                    origin=range_spec.id,
                )
            )
        if range_spec.upper is not None:
            vector = [Fraction(0)] * n
            vector[i] = Fraction(1)
            constraints.append(
                LinearConstraint(
                    tuple(vector),
                    range_spec.upper,
                    strict=not range_spec.upper_inclusive,
                    origin=range_spec.id,
                )
            )
    return constraints


def configuration_rows_and_bounds(
    spec: ConfigSpec,
    equations: tuple[EquationSpec, ...] | list[EquationSpec],
    ranges: tuple[RangeSpec, ...] | list[RangeSpec],
) -> tuple[list[tuple[tuple[Fraction, ...], Fraction]], list[BoxBound]]:
    """Convert domain constraints to equality rows and structured box bounds."""
    names = spec.parameter_names
    index = {name: i for i, name in enumerate(names)}
    n = len(names)
    equality_rows: list[tuple[tuple[Fraction, ...], Fraction]] = []

    for equation in equations:
        vector = [Fraction(0)] * n
        for name, coefficient in equation.coeffs:
            vector[index[name]] = coefficient
        equality_rows.append((tuple(vector), equation.rhs))

    bounds: list[BoxBound] = []
    for range_spec in ranges:
        variable = index[range_spec.parameter]
        if range_spec.lower is not None:
            bounds.append(
                BoxBound(
                    variable=variable,
                    endpoint=range_spec.lower,
                    inclusive=range_spec.lower_inclusive,
                    direction="lower",
                )
            )
        if range_spec.upper is not None:
            bounds.append(
                BoxBound(
                    variable=variable,
                    endpoint=range_spec.upper,
                    inclusive=range_spec.upper_inclusive,
                    direction="upper",
                )
            )
    return equality_rows, bounds


def configuration_is_feasible(
    spec: ConfigSpec,
    equations: tuple[EquationSpec, ...] | list[EquationSpec],
    ranges: tuple[RangeSpec, ...] | list[RangeSpec],
) -> bool:
    n = len(spec.parameter_names)
    rows, bounds = configuration_rows_and_bounds(spec, equations, ranges)
    return boxed_feasible(n, rows, bounds)


def switch_assignments(switch_names: tuple[str, ...]) -> list[dict[str, bool]]:
    """Return every Boolean assignment exactly once, in declaration order."""
    return [
        dict(zip(switch_names, values))
        for values in product((False, True), repeat=len(switch_names))
    ]


def extract_unsat_core(
    spec: ConfigSpec,
    equations: tuple[EquationSpec, ...],
    ranges: tuple[RangeSpec, ...],
) -> tuple[list[EquationSpec], list[RangeSpec]]:
    """Extract an inclusion-minimal unsatisfiable subset by deletion.

    The feasibility oracle is exact.  A constraint is retained exactly when
    deleting it from the current remaining set makes the system feasible.
    """
    def feasible(
        active_equations: list[EquationSpec], active_ranges: list[RangeSpec]
    ) -> bool:
        return configuration_is_feasible(spec, active_equations, active_ranges)

    if feasible(list(equations), list(ranges)):
        return [], []

    remaining_equations = list(equations)
    remaining_ranges = list(ranges)

    for equation in list(equations):
        trial = [item for item in remaining_equations if item.id != equation.id]
        if not feasible(trial, remaining_ranges):
            remaining_equations = trial

    for range_spec in list(ranges):
        trial = [item for item in remaining_ranges if item.id != range_spec.id]
        if not feasible(remaining_equations, trial):
            remaining_ranges = trial

    return remaining_equations, remaining_ranges


def _projection_dict(projection: Any) -> dict[str, Any]:
    return {
        "lower": fraction_text(projection.lower),
        "lower_strict": projection.lower_strict,
        "upper": fraction_text(projection.upper),
        "upper_strict": projection.upper_strict,
        "unique_value": fraction_text(projection.unique_value),
    }


def evaluate_combination(
    spec: ConfigSpec, index: int, switches: Mapping[str, bool]
) -> CombinationReport:
    active_equations = tuple(
        equation
        for equation in spec.equations
        if equation.when is None or equation.when.matches(switches)
    )
    active_ranges = tuple(
        range_spec
        for range_spec in spec.ranges
        if range_spec.when is None or range_spec.when.matches(switches)
    )

    names = spec.parameter_names
    equality_rows, bounds = configuration_rows_and_bounds(
        spec, active_equations, active_ranges
    )
    analysis = analyze_boxed_system(len(names), equality_rows, bounds)

    if not analysis.feasible:
        core_equations, core_ranges = extract_unsat_core(
            spec, active_equations, active_ranges
        )
        core = [equation_core_dict(eq) for eq in core_equations]
        core.extend(range_core_dict(rng) for rng in core_ranges)
        return CombinationReport(
            index=index,
            switches=dict(switches),
            status=INFEASIBLE,
            active_equation_ids=[eq.id for eq in active_equations],
            active_range_ids=[rng.id for rng in active_ranges],
            unsat_core=core,
        )

    parameter_status = {
        names[i]: analysis.statuses[i] for i in range(len(names))
    }
    values = {
        names[i]: analysis.values[i]
        for i in range(len(names))
        if analysis.statuses[i] == UNIQUE
    }
    projections = {
        names[i]: _projection_dict(analysis.projections[i]) for i in range(len(names))
    }
    witnesses = {
        names[i]: witness_to_dict(witness, names)
        for i, witness in analysis.witnesses.items()
    }
    status = UNIQUE if all(item == UNIQUE for item in parameter_status.values()) else MULTIPLE

    return CombinationReport(
        index=index,
        switches=dict(switches),
        status=status,
        active_equation_ids=[eq.id for eq in active_equations],
        active_range_ids=[rng.id for rng in active_ranges],
        values=values,
        parameter_status=parameter_status,
        projections=projections,
        witnesses=witnesses,
    )


def _blocker(
    service_name: str,
    combination: CombinationReport,
    parameter: str,
    unit: str,
    reason: str,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    blocker: dict[str, Any] = {
        "service": service_name,
        "combination": combination.index,
        "switches": dict(combination.switches),
        "parameter": parameter,
        "read_unit": unit,
        "reason": reason,
        "combination_status": combination.status,
    }
    if detail:
        blocker.update(detail)
    return blocker


def evaluate_services(
    spec: ConfigSpec, combinations: list[CombinationReport]
) -> tuple[dict[str, ServiceReport], list[dict[str, Any]]]:
    service_reports: dict[str, ServiceReport] = {}
    all_blockers: list[dict[str, Any]] = []

    for service in spec.services.values():
        reachable_indices: list[int] = []
        evaluations: list[dict[str, Any]] = []
        blockers: list[dict[str, Any]] = []
        read_units = dict(service.reads)

        for combination in combinations:
            reachable = (
                service.reachable.matches(combination.switches)
                if service.reachable is not None
                else True
            )
            if not reachable:
                continue
            reachable_indices.append(combination.index)

            parameter_evaluations: dict[str, Any] = {}
            for parameter_name, unit in service.reads:
                if combination.status == INFEASIBLE:
                    parameter_evaluations[parameter_name] = {
                        "status": INFEASIBLE,
                        "unit": unit,
                        "canonical_value": None,
                        "read_value": None,
                    }
                    blockers.append(
                        _blocker(
                            service.name,
                            combination,
                            parameter_name,
                            unit,
                            "reachable_combination_infeasible",
                        )
                    )
                    continue

                status = combination.parameter_status.get(parameter_name, MULTIPLE)
                canonical = combination.values.get(parameter_name)
                read_value = (
                    spec.registry.from_base(canonical, unit)
                    if canonical is not None
                    else None
                )
                parameter_evaluations[parameter_name] = {
                    "status": status,
                    "unit": unit,
                    "canonical_value": fraction_text(canonical),
                    "read_value": fraction_text(read_value),
                }

                if status != UNIQUE:
                    blockers.append(
                        _blocker(
                            service.name,
                            combination,
                            parameter_name,
                            unit,
                            "read_parameter_not_unique",
                            {"witness": combination.witnesses.get(parameter_name)},
                        )
                    )

            evaluations.append(
                {
                    "combination": combination.index,
                    "switches": dict(combination.switches),
                    "combination_status": combination.status,
                    "parameters": parameter_evaluations,
                }
            )

        service_report = ServiceReport(
            name=service.name,
            ok=not blockers,
            read_units=read_units,
            reachable_combinations=reachable_indices,
            evaluations=evaluations,
            blockers=blockers,
        )
        service_reports[service.name] = service_report
        all_blockers.extend(blockers)

    return service_reports, all_blockers


def preflight(
    spec: ConfigSpec | Mapping[str, Any],
    *,
    max_switch_combinations: int | None = None,
) -> PreflightReport:
    """Validate and evaluate a configuration release specification.

    Returns a :class:`PreflightReport`.  The report's ``approved`` field is
    true exactly when every read parameter of every service is unique in every
    switch combination reachable by that service.
    """
    config = ConfigSpec.from_dict(spec)

    assignments = switch_assignments(config.switch_names)
    if max_switch_combinations is not None and len(assignments) > max_switch_combinations:
        from .errors import SpecError

        raise SpecError(
            f"switch combination count {len(assignments)} exceeds limit "
            f"{max_switch_combinations}"
        )

    combinations = [
        evaluate_combination(config, index, assignment)
        for index, assignment in enumerate(assignments)
    ]

    service_reports, blockers = evaluate_services(config, combinations)
    counts = {UNIQUE: 0, INFEASIBLE: 0, MULTIPLE: 0}
    for combination in combinations:
        counts[combination.status] += 1

    warnings: list[str] = []
    if not config.services:
        warnings.append("no services declared; the service-read release gate is vacuous")
    reachable_by_some_service = {
        index
        for service in service_reports.values()
        for index in service.reachable_combinations
    }
    for combination in combinations:
        if combination.index not in reachable_by_some_service and (
            combination.status != UNIQUE
        ):
            warnings.append(
                f"combination {combination.index} {combination.status} but is not reachable "
                "by any declared service"
            )

    approved = all(service.ok for service in service_reports.values())
    return PreflightReport(
        version=config.version,
        approved=approved,
        switch_names=list(config.switch_names),
        parameter_names=list(config.parameter_names),
        combination_count=len(combinations),
        combination_status_counts=counts,
        combinations=combinations,
        services=service_reports,
        blockers=blockers,
        warnings=warnings,
    )


# Public convenience alias.
evaluate_config = preflight
