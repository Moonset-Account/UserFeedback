"""JSON-friendly configuration model and strict specification parser."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping

from .errors import SpecError
from .predicates import (
    AnyPredicate,
    Predicate,
    parse_when,
)
from .units import UnitRegistry, parse_rational

MAX_PARAMETERS = 8

_QUANTITY_STRING = re.compile(
    r"^\s*(?P<value>[+-]?(?:\d+/\d+|\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?))"
    r"\s*(?P<unit>[A-Za-z%µ‰][A-Za-z0-9_µ‰]*)?\s*$"
)


@dataclass(frozen=True)
class Quantity:
    canonical: Fraction
    unit: str
    raw_value: Any


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    unit: str = "count"
    description: str | None = None


@dataclass(frozen=True)
class EquationSpec:
    id: str
    # Coefficients in the normalized equation A x = rhs.
    coeffs: tuple[tuple[str, Fraction], ...]
    rhs: Fraction
    dimension: str | None
    when: Predicate | None
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class RangeSpec:
    id: str
    parameter: str
    lower: Fraction | None
    lower_inclusive: bool
    upper: Fraction | None
    upper_inclusive: bool
    when: Predicate | None
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    reads: tuple[tuple[str, str], ...]
    reachable: Predicate | None
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False)


def _context_error(context: str, exc: Exception) -> SpecError:
    return SpecError(f"invalid {context}: {exc}")


def parse_quantity(
    raw: Any,
    registry: UnitRegistry,
    context: str,
    default_unit: str | None = None,
) -> Quantity:
    """Parse a quantity in dict, pair, string or bare-number form."""
    if isinstance(raw, Quantity):
        return raw

    value: Any
    unit: str | None = None

    if isinstance(raw, Mapping):
        if "value" in raw or "amount" in raw or "number" in raw:
            value = raw.get("value", raw.get("amount", raw.get("number")))
            unit = raw.get("unit", raw.get("units", raw.get("u")))
        elif "canonical" in raw:
            return Quantity(Fraction(raw["canonical"]), str(raw.get("unit", "base")), raw)
        else:
            raise SpecError(f"{context}: quantity mapping needs 'value' and 'unit'")
    elif isinstance(raw, (list, tuple)):
        if len(raw) != 2:
            raise SpecError(f"{context}: quantity pair must have exactly [value, unit]")
        value, unit = raw
    elif isinstance(raw, str):
        match = _QUANTITY_STRING.match(raw)
        if not match:
            raise SpecError(f"{context}: cannot parse quantity string {raw!r}")
        value = match.group("value")
        unit = match.group("unit")
    else:
        value = raw
        unit = None

    if value is None:
        raise SpecError(f"{context}: quantity value is missing")
    if unit is None:
        unit = default_unit or "count"
    if not isinstance(unit, str):
        raise SpecError(f"{context}: unit must be a string, got {unit!r}")

    try:
        canonical = registry.to_base(value, unit)
    except Exception as exc:
        raise _context_error(context, exc) from exc
    return Quantity(canonical=canonical, unit=unit, raw_value=value)


def _parse_term_list(raw: Any, parameters: Mapping[str, ParameterSpec], context: str) -> list[tuple[str, Fraction]]:
    if raw is None:
        return []
    terms: list[tuple[str, Fraction]] = []

    if isinstance(raw, Mapping):
        # A mapping may be {parameter: coefficient}.  A quantity mapping has
        # already been handled by callers; here all keys must be parameters.
        for name, coefficient in raw.items():
            if name not in parameters:
                raise SpecError(f"{context}: unknown parameter {name!r}")
            if isinstance(coefficient, Mapping) and "coefficient" in coefficient:
                coefficient = coefficient["coefficient"]
            terms.append((str(name), parse_rational(coefficient)))
        return terms

    if not isinstance(raw, (list, tuple)):
        raise SpecError(f"{context}: terms must be a list or mapping")

    for index, item in enumerate(raw):
        if isinstance(item, Mapping):
            name = item.get("parameter", item.get("param", item.get("name", item.get("variable"))))
            if name is None:
                raise SpecError(f"{context}[{index}]: term needs 'parameter'")
            coefficient = item.get("coefficient", item.get("coef", item.get("factor", 1)))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            name, coefficient = item
        else:
            raise SpecError(f"{context}[{index}]: invalid term {item!r}")
        name = str(name)
        if name not in parameters:
            raise SpecError(f"{context}: unknown parameter {name!r}")
        terms.append((name, parse_rational(coefficient)))
    return terms


def _dimension_of_unit(unit: str, registry: UnitRegistry, context: str) -> str:
    try:
        return registry.dimension(unit)
    except Exception as exc:
        raise _context_error(context, exc) from exc


def _check_dimensions(dimensions: Iterable[str | None], context: str) -> str | None:
    present = {dimension for dimension in dimensions if dimension is not None}
    if len(present) > 1:
        raise SpecError(f"{context}: mixing dimensions {sorted(present)} in one linear equation")
    return next(iter(present), None)


def _parse_parameters(raw: Any, registry: UnitRegistry) -> dict[str, ParameterSpec]:
    if raw is None:
        return {}
    parameters: dict[str, ParameterSpec] = {}
    if isinstance(raw, Mapping):
        items = raw.items()
        for name, spec in items:
            name = str(name)
            if not name:
                raise SpecError("parameter names must be non-empty")
            if isinstance(spec, str):
                unit, description = spec, None
            elif isinstance(spec, Mapping):
                unit = str(spec.get("unit", spec.get("units", "count")))
                description = spec.get("description")
                if description is not None:
                    description = str(description)
            else:
                raise SpecError(f"parameter {name!r} specification must be a unit string or mapping")
            _dimension_of_unit(unit, registry, f"parameter {name!r}")
            if name in parameters:
                raise SpecError(f"duplicate parameter {name!r}")
            parameters[name] = ParameterSpec(name=name, unit=unit, description=description)
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, Mapping) or "name" not in item:
                raise SpecError("parameter list entries must be mappings with 'name'")
            name = str(item["name"])
            unit = str(item.get("unit", item.get("units", "count")))
            _dimension_of_unit(unit, registry, f"parameter {name!r}")
            if name in parameters:
                raise SpecError(f"duplicate parameter {name!r}")
            parameters[name] = ParameterSpec(
                name=name,
                unit=unit,
                description=str(item["description"]) if item.get("description") is not None else None,
            )
    else:
        raise SpecError("'parameters' must be a mapping or list")

    if len(parameters) > MAX_PARAMETERS:
        raise SpecError(
            f"at most {MAX_PARAMETERS} parameters are supported, got {len(parameters)}"
        )
    return parameters


def _parse_switches(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    names: list[str] = []
    if isinstance(raw, Mapping):
        for name, value in raw.items():
            name = str(name)
            if not name:
                raise SpecError("switch names must be non-empty")
            # A boolean or metadata mapping is a declaration; values are
            # enumerated by the preflight engine rather than fixed here.
            if value is not None and not isinstance(value, (bool, Mapping, str, int)):
                raise SpecError(f"invalid switch declaration for {name!r}")
            names.append(name)
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                name = item
            elif isinstance(item, Mapping) and "name" in item:
                name = str(item["name"])
            else:
                raise SpecError("switch list entries must be names or mappings with 'name'")
            if not name:
                raise SpecError("switch names must be non-empty")
            names.append(name)
    else:
        raise SpecError("'switches' must be a list or mapping")
    if len(set(names)) != len(names):
        raise SpecError(f"duplicate switch names: {names!r}")
    return tuple(names)


def _parse_side(
    side: Any,
    registry: UnitRegistry,
    parameters: Mapping[str, ParameterSpec],
    context: str,
) -> tuple[dict[str, Fraction], Fraction, str | None]:
    if side is None:
        return {}, Fraction(0), None

    # A side may be {"terms": [...], "constant": quantity}.
    if isinstance(side, Mapping) and ("terms" in side or "coefficients" in side):
        terms_raw = side.get("terms", side.get("coefficients"))
        terms = _parse_term_list(terms_raw, parameters, context)
        default_unit = parameters[terms[0][0]].unit if terms else "count"
        constant_raw = side.get("constant", side.get("offset", side.get("value", 0)))
        constant = parse_quantity(constant_raw, registry, context, default_unit)
        dimension = _check_dimensions(
            [parameters[name].unit and registry.dimension(parameters[name].unit) for name, _ in terms]
            + [registry.dimension(constant.unit)],
            context,
        )
        return dict(terms), constant.canonical, dimension

    # A mapping of parameter -> coefficient is a term side.
    if isinstance(side, Mapping) and all(key in parameters for key in side):
        terms = _parse_term_list(side, parameters, context)
        dimensions = [registry.dimension(parameters[name].unit) for name, _ in terms]
        return dict(terms), Fraction(0), _check_dimensions(dimensions, context)

    # Everything else is a constant quantity.
    quantity = parse_quantity(side, registry, context, "count")
    return {}, quantity.canonical, registry.dimension(quantity.unit)


def _parse_equation(
    raw: Any,
    index: int,
    registry: UnitRegistry,
    parameters: Mapping[str, ParameterSpec],
    switch_names: tuple[str, ...],
    seen_ids: set[str],
) -> EquationSpec:
    if not isinstance(raw, Mapping):
        raise SpecError(f"equations[{index}] must be a mapping")
    cid = str(raw.get("id") or raw.get("name") or f"equation-{index + 1}")
    if cid in seen_ids:
        raise SpecError(f"duplicate constraint id {cid!r}")
    seen_ids.add(cid)
    context = f"equation {cid!r}"
    when = parse_when(raw.get("when"), switch_names)

    coefficients: dict[str, Fraction] = {}
    rhs = Fraction(0)
    dimension: str | None = None

    target = raw.get("target", raw.get("output", raw.get("target_parameter")))

    if target is not None:
        target = str(target)
        if target not in parameters:
            raise SpecError(f"{context}: unknown target parameter {target!r}")
        target_spec = parameters[target]
        target_dimension = registry.dimension(target_spec.unit)

        terms = _parse_term_list(
            raw.get("terms", raw.get("coefficients", raw.get("sources"))),
            parameters,
            context,
        )
        dimensions = [target_dimension]
        for name, _ in terms:
            dimensions.append(registry.dimension(parameters[name].unit))

        offset_raw = raw.get("offset", raw.get("constant", raw.get("rhs", raw.get("value", 0))))
        offset = parse_quantity(offset_raw, registry, context, target_spec.unit)
        dimensions.append(registry.dimension(offset.unit))
        dimension = _check_dimensions(dimensions, context)

        coefficients[target] = Fraction(1)
        for name, coefficient in terms:
            coefficients[name] = coefficients.get(name, Fraction(0)) - coefficient
        rhs = offset.canonical

    elif "coeffs" in raw or "coefficients" in raw and "rhs" in raw:
        terms = _parse_term_list(raw.get("coeffs", raw.get("coefficients")), parameters, context)
        if not terms:
            raise SpecError(f"{context}: direct equation requires coefficients")
        default_unit = parameters[terms[0][0]].unit
        rhs_quantity = parse_quantity(
            raw.get("rhs", raw.get("constant", raw.get("offset", 0))),
            registry,
            context,
            default_unit,
        )
        dimensions = [registry.dimension(parameters[name].unit) for name, _ in terms]
        dimensions.append(registry.dimension(rhs_quantity.unit))
        dimension = _check_dimensions(dimensions, context)
        coefficients.update(terms)
        rhs = rhs_quantity.canonical

    elif "left" in raw or "lhs" in raw or "right" in raw or "rhs_side" in raw:
        left_terms, left_const, left_dim = _parse_side(
            raw.get("left", raw.get("lhs")), registry, parameters, f"{context} left side"
        )
        right_terms, right_const, right_dim = _parse_side(
            raw.get("right", raw.get("rhs_side")), registry, parameters, f"{context} right side"
        )
        for name, coefficient in left_terms.items():
            coefficients[name] = coefficients.get(name, Fraction(0)) + coefficient
        for name, coefficient in right_terms.items():
            coefficients[name] = coefficients.get(name, Fraction(0)) - coefficient
        rhs = right_const - left_const
        dimension = _check_dimensions([left_dim, right_dim], context)
        # Constants are included in side dimensions; variable dimensions were
        # checked inside _parse_side.

    elif "terms" in raw:
        terms = _parse_term_list(raw["terms"], parameters, context)
        if not terms:
            raise SpecError(f"{context}: equation terms must not be empty")
        default_unit = parameters[terms[0][0]].unit
        offset = parse_quantity(
            raw.get("offset", raw.get("constant", raw.get("rhs", 0))),
            registry,
            context,
            default_unit,
        )
        dimensions = [registry.dimension(parameters[name].unit) for name, _ in terms]
        dimensions.append(registry.dimension(offset.unit))
        dimension = _check_dimensions(dimensions, context)
        coefficients.update(terms)
        rhs = offset.canonical

    else:
        raise SpecError(
            f"{context}: expected 'target' definition, 'coeffs'/'rhs', "
            "or 'left'/'right' linear equality"
        )

    return EquationSpec(
        id=cid,
        coeffs=tuple(sorted(coefficients.items())),
        rhs=rhs,
        dimension=dimension,
        when=when,
        raw=raw,
    )


def _parse_range(
    raw: Any,
    index: int,
    registry: UnitRegistry,
    parameters: Mapping[str, ParameterSpec],
    switch_names: tuple[str, ...],
    seen_ids: set[str],
) -> RangeSpec:
    if not isinstance(raw, Mapping):
        raise SpecError(f"ranges[{index}] must be a mapping")
    cid = str(raw.get("id") or raw.get("name") or f"range-{index + 1}")
    if cid in seen_ids:
        raise SpecError(f"duplicate constraint id {cid!r}")
    seen_ids.add(cid)
    context = f"range {cid!r}"

    parameter_name = raw.get("parameter", raw.get("param", raw.get("name")))
    if parameter_name is None:
        raise SpecError(f"{context}: missing 'parameter'")
    parameter_name = str(parameter_name)
    if parameter_name not in parameters:
        raise SpecError(f"{context}: unknown parameter {parameter_name!r}")
    parameter = parameters[parameter_name]
    parameter_dimension = registry.dimension(parameter.unit)

    lower_raw = raw.get("min", raw.get("minimum", raw.get("lower", raw.get("from"))))
    upper_raw = raw.get("max", raw.get("maximum", raw.get("upper", raw.get("to"))))
    interval = raw.get("interval", raw.get("bounds"))
    if interval is not None:
        if isinstance(interval, Mapping):
            lower_raw = interval.get("min", interval.get("lower", lower_raw))
            upper_raw = interval.get("max", interval.get("upper", upper_raw))
        elif isinstance(interval, (list, tuple)) and len(interval) == 2:
            lower_raw, upper_raw = interval

    global_inclusive = raw.get("inclusive", True)
    if not isinstance(global_inclusive, bool):
        raise SpecError(f"{context}: 'inclusive' must be a boolean")
    lower_inclusive = raw.get(
        "min_inclusive", raw.get("lower_inclusive", raw.get("minimum_inclusive", global_inclusive))
    )
    upper_inclusive = raw.get(
        "max_inclusive", raw.get("upper_inclusive", raw.get("maximum_inclusive", global_inclusive))
    )
    if not isinstance(lower_inclusive, bool) or not isinstance(upper_inclusive, bool):
        raise SpecError(f"{context}: endpoint inclusivity flags must be booleans")

    lower = upper = None
    if lower_raw is not None:
        quantity = parse_quantity(lower_raw, registry, f"{context} lower bound", parameter.unit)
        if registry.dimension(quantity.unit) != parameter_dimension:
            raise SpecError(
                f"{context}: lower unit {quantity.unit!r} is incompatible with parameter unit "
                f"{parameter.unit!r}"
            )
        lower = quantity.canonical
    if upper_raw is not None:
        quantity = parse_quantity(upper_raw, registry, f"{context} upper bound", parameter.unit)
        if registry.dimension(quantity.unit) != parameter_dimension:
            raise SpecError(
                f"{context}: upper unit {quantity.unit!r} is incompatible with parameter unit "
                f"{parameter.unit!r}"
            )
        upper = quantity.canonical

    if lower is None and upper is None:
        raise SpecError(f"{context}: at least one of min/max is required")

    return RangeSpec(
        id=cid,
        parameter=parameter_name,
        lower=lower,
        lower_inclusive=lower_inclusive,
        upper=upper,
        upper_inclusive=upper_inclusive,
        when=parse_when(raw.get("when"), switch_names),
        raw=raw,
    )


def _parse_services(
    raw: Any,
    registry: UnitRegistry,
    parameters: Mapping[str, ParameterSpec],
    switch_names: tuple[str, ...],
) -> dict[str, ServiceSpec]:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        entries = raw.items()
    elif isinstance(raw, list):
        entries = []
        for item in raw:
            if not isinstance(item, Mapping) or "name" not in item:
                raise SpecError("service list entries must contain 'name'")
            entries.append((str(item["name"]), item))
    else:
        raise SpecError("'services' must be a mapping or list")

    services: dict[str, ServiceSpec] = {}
    for name, service_raw in entries:
        name = str(name)
        if not isinstance(service_raw, Mapping):
            raise SpecError(f"service {name!r} must be a mapping")
        if name in services:
            raise SpecError(f"duplicate service {name!r}")

        reads_raw = service_raw.get("reads", service_raw.get("read_units", {}))
        reads: list[tuple[str, str]] = []
        if isinstance(reads_raw, Mapping):
            for parameter_name, unit in reads_raw.items():
                parameter_name = str(parameter_name)
                if parameter_name not in parameters:
                    raise SpecError(f"service {name!r} reads unknown parameter {parameter_name!r}")
                if not isinstance(unit, str):
                    raise SpecError(f"service {name!r} read unit for {parameter_name!r} must be a string")
                parameter_dimension = registry.dimension(parameters[parameter_name].unit)
                read_dimension = _dimension_of_unit(unit, registry, f"service {name!r} read {parameter_name!r}")
                if parameter_dimension != read_dimension:
                    raise SpecError(
                        f"service {name!r}: read unit {unit!r} incompatible with parameter "
                        f"{parameter_name!r} unit {parameters[parameter_name].unit!r}"
                    )
                reads.append((parameter_name, unit))
        elif isinstance(reads_raw, list):
            for item in reads_raw:
                if isinstance(item, Mapping):
                    parameter_name = str(item.get("parameter", item.get("name")))
                    unit = item.get("unit", item.get("units"))
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    parameter_name, unit = item
                else:
                    raise SpecError(f"service {name!r} has invalid read entry {item!r}")
                if parameter_name not in parameters:
                    raise SpecError(f"service {name!r} reads unknown parameter {parameter_name!r}")
                if not isinstance(unit, str):
                    raise SpecError(f"service {name!r} read unit for {parameter_name!r} must be a string")
                parameter_dimension = registry.dimension(parameters[parameter_name].unit)
                read_dimension = registry.dimension(unit)
                if parameter_dimension != read_dimension:
                    raise SpecError(
                        f"service {name!r}: read unit {unit!r} incompatible with parameter "
                        f"{parameter_name!r} unit {parameters[parameter_name].unit!r}"
                    )
                reads.append((parameter_name, unit))
        else:
            raise SpecError(f"service {name!r}: 'reads' must be a mapping or list")

        reachable_raw = service_raw.get("reachable_when", service_raw.get("when"))
        reachable = parse_when(reachable_raw, switch_names) if reachable_raw is not None else None

        explicit = service_raw.get("reachable", service_raw.get("reachable_combinations"))
        if explicit is not None:
            if not isinstance(explicit, list):
                raise SpecError(f"service {name!r}: 'reachable' must be a list of switch assignments")
            nodes = [parse_when(assignment, switch_names) for assignment in explicit]
            explicit_predicate: Predicate = AnyPredicate(tuple(nodes))
            reachable = explicit_predicate if reachable is None else AnyPredicate((reachable, explicit_predicate))

        services[name] = ServiceSpec(
            name=name,
            reads=tuple(reads),
            reachable=reachable,
            raw=service_raw,
        )
    return services


class ConfigSpec:
    """Parsed and validated configuration specification."""

    def __init__(
        self,
        version: str,
        switch_names: tuple[str, ...],
        parameters: dict[str, ParameterSpec],
        equations: tuple[EquationSpec, ...],
        ranges: tuple[RangeSpec, ...],
        services: dict[str, ServiceSpec],
        registry: UnitRegistry,
        raw: Mapping[str, Any],
    ) -> None:
        self.version = version
        self.switch_names = switch_names
        self.parameters = parameters
        self.equations = equations
        self.ranges = ranges
        self.services = services
        self.registry = registry
        self.raw = raw

    @property
    def parameter_names(self) -> tuple[str, ...]:
        return tuple(self.parameters)

    def parameter_index(self, name: str) -> int:
        try:
            return self.parameter_names.index(name)
        except ValueError as exc:
            raise SpecError(f"unknown parameter {name!r}") from exc

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | ConfigSpec) -> ConfigSpec:
        if isinstance(data, ConfigSpec):
            return data
        if not isinstance(data, Mapping):
            raise SpecError("configuration specification must be a mapping")

        version = data.get("version", data.get("config_version"))
        if version is None:
            raise SpecError("configuration 'version' is required")
        version = str(version)
        if not version.strip():
            raise SpecError("configuration 'version' must be non-empty")

        custom_units = data.get("units", {})
        if custom_units is None:
            custom_units = {}
        if not isinstance(custom_units, Mapping):
            raise SpecError("'units' must be a mapping")
        registry = UnitRegistry(custom_units)

        switch_raw = data.get("switches", data.get("switch_names"))
        switch_names = _parse_switches(switch_raw)
        parameters = _parse_parameters(data.get("parameters", {}), registry)

        seen_ids: set[str] = set()
        equations_raw = data.get("equations", [])
        if equations_raw is None:
            equations_raw = []
        if not isinstance(equations_raw, list):
            raise SpecError("'equations' must be a list")
        equations = tuple(
            _parse_equation(item, index, registry, parameters, switch_names, seen_ids)
            for index, item in enumerate(equations_raw)
        )

        ranges_raw = data.get("ranges", data.get("constraints", []))
        if ranges_raw is None:
            ranges_raw = []
        if not isinstance(ranges_raw, list):
            raise SpecError("'ranges' must be a list")
        ranges = tuple(
            _parse_range(item, index, registry, parameters, switch_names, seen_ids)
            for index, item in enumerate(ranges_raw)
        )

        services = _parse_services(
            data.get("services", {}), registry, parameters, switch_names
        )

        return cls(
            version=version,
            switch_names=switch_names,
            parameters=parameters,
            equations=equations,
            ranges=ranges,
            services=services,
            registry=registry,
            raw=data,
        )
