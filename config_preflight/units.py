"""Exact unit registry and rational quantity conversion.

The solver works in one canonical base unit per physical dimension.  All
conversion factors are :class:`fractions.Fraction` values, so decimal inputs
such as ``0.1`` and unit factors such as ``1/1000`` are exact.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any, Mapping

from .errors import UnitError

__all__ = ["UnitError", "UnitRegistry", "parse_rational"]


def parse_rational(value: Any) -> Fraction:
    """Parse an exact rational from int, Fraction, decimal string or float.

    Floats are parsed through their shortest decimal representation via
    ``Fraction(str(value))``; this avoids exposing binary floating-point noise
    for ordinary JSON numbers such as ``0.1``.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"cannot parse rational value {value!r}") from exc
    raise TypeError(f"cannot parse rational value {value!r}")


# Name -> (dimension, factor relative to the canonical base unit).
_BUILTIN_UNITS: dict[str, tuple[str, Fraction]] = {}


def _register(names: tuple[str, ...], dimension: str, factor: str | int | Fraction) -> None:
    factor_value = parse_rational(factor)
    for name in names:
        _BUILTIN_UNITS[name] = (dimension, factor_value)


_register(
    ("ns", "nanosecond", "nanoseconds", "nanosecond"),
    "duration",
    Fraction(1, 1_000_000_000),
)
_register(
    ("us", "µs", "microsecond", "microseconds"),
    "duration",
    Fraction(1, 1_000_000),
)
_register(
    ("ms", "millisecond", "milliseconds"),
    "duration",
    Fraction(1, 1_000),
)
_register(("s", "sec", "second", "seconds"), "duration", Fraction(1))
_register(("min", "minute", "minutes"), "duration", Fraction(60))
_register(("h", "hr", "hour", "hours"), "duration", Fraction(3_600))
_register(("day", "d", "days"), "duration", Fraction(86_400))

# Counts are dimensionless in the algebra, but entity names are kept as useful
# aliases for thread pools, queue backlogs, connections and tasks.
_register(
    (
        "count",
        "counts",
        "item",
        "items",
        "thread",
        "threads",
        "worker",
        "workers",
        "pool",
        "pools",
        "connection",
        "connections",
        "request",
        "requests",
        "task",
        "tasks",
        "job",
        "jobs",
    ),
    "count",
    Fraction(1),
)

_register(("1", "unit", "units", "ratio", "ratios", "fraction", "fractions"), "dimensionless", Fraction(1))
_register(("percent", "percentage", "%"), "dimensionless", Fraction(1, 100))
_register(("permille", "per_mille", "‰"), "dimensionless", Fraction(1, 1_000))


class UnitRegistry:
    """Resolve units and convert exact rational quantities."""

    def __init__(self, custom: Mapping[str, Any] | None = None) -> None:
        self._units: dict[str, tuple[str, Fraction]] = dict(_BUILTIN_UNITS)
        if custom:
            for name, definition in custom.items():
                if not isinstance(name, str) or not name:
                    raise UnitError("custom unit names must be non-empty strings")
                if isinstance(definition, str):
                    dimension = "custom"
                    factor = parse_rational(definition)
                elif isinstance(definition, Mapping):
                    if "dimension" not in definition or "factor" not in definition:
                        raise UnitError(
                            f"custom unit {name!r} requires 'dimension' and 'factor'"
                        )
                    dimension = str(definition["dimension"])
                    factor = parse_rational(definition["factor"])
                    aliases = definition.get("aliases", ())
                    if isinstance(aliases, str):
                        aliases = (aliases,)
                    for alias in aliases:
                        self._units[str(alias)] = (dimension, factor)
                else:
                    raise UnitError(f"invalid custom unit definition for {name!r}")
                self._units[name] = (dimension, factor)

    def resolve(self, unit: str | None) -> tuple[str, Fraction]:
        """Return ``(dimension, factor_to_canonical_base)`` for a unit."""
        if unit is None:
            return "count", Fraction(1)
        if not isinstance(unit, str):
            raise UnitError(f"unit must be a string, got {type(unit).__name__}")
        key = unit.strip()
        if key in self._units:
            return self._units[key]
        lowered = key.lower()
        for candidate, value in self._units.items():
            if candidate.lower() == lowered:
                return value
        raise UnitError(f"unknown unit {unit!r}")

    def dimension(self, unit: str | None) -> str:
        return self.resolve(unit)[0]

    def factor(self, unit: str | None) -> Fraction:
        return self.resolve(unit)[1]

    def to_base(self, value: Any, unit: str | None) -> Fraction:
        """Convert a numeric value expressed in ``unit`` to the base unit."""
        amount = parse_rational(value)
        _, factor = self.resolve(unit)
        return amount * factor

    def from_base(self, canonical_value: Fraction, unit: str | None) -> Fraction:
        """Convert a canonical base-unit value into ``unit``."""
        _, factor = self.resolve(unit)
        return Fraction(canonical_value) / factor

    def convert(self, value: Any, source_unit: str | None, target_unit: str | None) -> Fraction:
        """Convert an exact value between two units of the same dimension."""
        source_dimension, source_factor = self.resolve(source_unit)
        target_dimension, target_factor = self.resolve(target_unit)
        if source_dimension != target_dimension:
            raise UnitError(
                f"incompatible units: {source_unit!r} has dimension "
                f"{source_dimension!r}, but {target_unit!r} has dimension "
                f"{target_dimension!r}"
            )
        canonical = parse_rational(value) * source_factor
        return canonical / target_factor
