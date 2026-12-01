"""Report data structures and exact JSON serialization."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Mapping

from .model import EquationSpec, RangeSpec
from .predicates import predicate_to_dict
from .solver import TwoValueWitness


def fraction_text(value: Fraction | None) -> str | None:
    return None if value is None else str(value)


def witness_to_dict(witness: TwoValueWitness, names: tuple[str, ...]) -> dict[str, Any]:
    differences: dict[str, list[str]] = {}
    for index in witness.differing_indices():
        name = names[index]
        differences[name] = [
            str(witness.first_assignment[index]),
            str(witness.second_assignment[index]),
        ]
    return {
        "parameter": names[witness.parameter_index],
        "first_parameter_value": str(witness.first_value),
        "second_parameter_value": str(witness.second_value),
        "first_assignment": {
            names[index]: str(value) for index, value in witness.first_assignment.items()
        },
        "second_assignment": {
            names[index]: str(value) for index, value in witness.second_assignment.items()
        },
        "differences": differences,
        "note": "The two complete feasible assignments are distinct and differ in the named parameter(s).",
    }


def equation_core_dict(eq: EquationSpec) -> dict[str, Any]:
    return {
        "kind": "equation",
        "id": eq.id,
        "coefficients": {name: str(coefficient) for name, coefficient in eq.coeffs},
        "rhs": str(eq.rhs),
        "dimension": eq.dimension,
        "when": predicate_to_dict(eq.when),
        "normalized_form": _equation_form(eq),
    }


def range_core_dict(range_spec: RangeSpec) -> dict[str, Any]:
    return {
        "kind": "range",
        "id": range_spec.id,
        "parameter": range_spec.parameter,
        "lower": fraction_text(range_spec.lower),
        "lower_inclusive": range_spec.lower_inclusive,
        "upper": fraction_text(range_spec.upper),
        "upper_inclusive": range_spec.upper_inclusive,
        "when": predicate_to_dict(range_spec.when),
    }


def _equation_form(eq: EquationSpec) -> str:
    terms: list[str] = []
    for name, coefficient in eq.coeffs:
        if coefficient == 1:
            terms.append(name)
        elif coefficient == -1:
            terms.append(f"-{name}")
        else:
            terms.append(f"({coefficient})*{name}")
    left = " + ".join(terms).replace("+ -", "- ")
    return f"{left} = {eq.rhs}"


@dataclass
class CombinationReport:
    index: int
    switches: dict[str, bool]
    status: str
    active_equation_ids: list[str]
    active_range_ids: list[str]
    values: dict[str, Fraction] = field(default_factory=dict)
    parameter_status: dict[str, str] = field(default_factory=dict)
    projections: dict[str, dict[str, Any]] = field(default_factory=dict)
    witnesses: dict[str, dict[str, Any]] = field(default_factory=dict)
    unsat_core: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "switches": dict(self.switches),
            "status": self.status,
            "active_equation_ids": list(self.active_equation_ids),
            "active_range_ids": list(self.active_range_ids),
            "unique_values": {name: str(value) for name, value in self.values.items()},
            "parameter_status": dict(self.parameter_status),
            "projections": self.projections,
            "witnesses": self.witnesses,
            "unsat_core": self.unsat_core,
        }


@dataclass
class ServiceReport:
    name: str
    ok: bool
    read_units: dict[str, str]
    reachable_combinations: list[int]
    evaluations: list[dict[str, Any]]
    blockers: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "read_units": dict(self.read_units),
            "reachable_combinations": list(self.reachable_combinations),
            "evaluations": self.evaluations,
            "blockers": self.blockers,
        }


@dataclass
class PreflightReport:
    version: str
    approved: bool
    switch_names: list[str]
    parameter_names: list[str]
    combination_count: int
    combination_status_counts: dict[str, int]
    combinations: list[CombinationReport]
    services: dict[str, ServiceReport]
    blockers: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "approved": self.approved,
            "switch_names": list(self.switch_names),
            "parameter_names": list(self.parameter_names),
            "combination_count": self.combination_count,
            "combination_status_counts": dict(self.combination_status_counts),
            "combinations": [combination.to_dict() for combination in self.combinations],
            "services": {name: service.to_dict() for name, service in self.services.items()},
            "blockers": self.blockers,
            "warnings": list(self.warnings),
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            indent=indent,
            sort_keys=False,
            allow_nan=False,
        )


def json_loads(text: str) -> Mapping[str, Any]:
    return json.loads(text)
