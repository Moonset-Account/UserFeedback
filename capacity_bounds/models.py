"""Data model for the capacity-bound analysis library.

All numeric inputs are exact rationals: ``int``, ``fractions.Fraction`` or
strings such as ``"3/10"`` / ``"0.25"``.  Floats are rejected on purpose so
that every computed bound stays exact.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Union

NumberLike = Union[int, str, Fraction]


def as_fraction(value, *, field_name: str = "value") -> Fraction:
    """Convert an exact-rational input to :class:`Fraction`."""
    if isinstance(value, bool):
        raise TypeError(f"{field_name}: bool is not a valid rational")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(
                f"{field_name}: cannot parse {value!r} as a fraction"
            ) from exc
    raise TypeError(
        f"{field_name}: expected int/Fraction/str, got {type(value).__name__}"
    )


@dataclass(frozen=True)
class Route:
    """One candidate route; routes sharing ``backend`` share its capacity."""

    name: str
    backend: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("route name must be a non-empty string")
        if not isinstance(self.backend, str) or not self.backend:
            raise ValueError("route backend must be a non-empty string")


@dataclass(frozen=True)
class Request:
    """A request with a priority (larger is served first) and a demand."""

    name: str
    priority: int
    demand: Fraction

    def __post_init__(self):
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise TypeError("priority must be an int")
        demand = as_fraction(self.demand, field_name="demand")
        if demand <= 0:
            raise ValueError("demand must be positive")
        object.__setattr__(self, "demand", demand)


@dataclass(frozen=True)
class Scenario:
    """One joint failure scenario (or the no-failure baseline).

    ``failed_domains`` characterises the scenario for the observations;
    ``routes`` lists the available routes in preference order and
    ``capacities`` maps each backend to its instance carrying limit.
    """

    name: str
    failed_domains: frozenset
    routes: tuple
    capacities: dict

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("scenario name must be a non-empty string")
        object.__setattr__(self, "failed_domains", frozenset(self.failed_domains))
        routes = tuple(self.routes)
        if len({r.name for r in routes}) != len(routes):
            raise ValueError(f"scenario {self.name!r}: duplicate route names")
        object.__setattr__(self, "routes", routes)
        caps = {}
        for backend, limit in self.capacities.items():
            limit = as_fraction(limit, field_name=f"capacity[{backend!r}]")
            if limit < 0:
                raise ValueError(f"capacity[{backend!r}] must be non-negative")
            caps[backend] = limit
        object.__setattr__(self, "capacities", caps)
        for route in routes:
            if not isinstance(route, Route):
                raise TypeError("routes must be Route instances")
            if route.backend not in caps:
                raise ValueError(
                    f"scenario {self.name!r}: route {route.name!r} references "
                    f"unknown backend {route.backend!r}"
                )


@dataclass(frozen=True)
class Observation:
    """An observed interval on a (joint) failure rate.

    ``domains`` of length 1 is a marginal failure rate, length >= 2 a joint
    failure rate.  ``lower``/``upper`` are exact rationals in [0, 1].
    """

    domains: tuple
    lower: Fraction
    upper: Fraction
    label: str = ""

    def __post_init__(self):
        domains = tuple(self.domains)
        if not domains:
            raise ValueError("observation must reference at least one domain")
        if len(set(domains)) != len(domains):
            raise ValueError("observation domains must be distinct")
        object.__setattr__(self, "domains", domains)
        lower = as_fraction(self.lower, field_name="lower")
        upper = as_fraction(self.upper, field_name="upper")
        if not (Fraction(0) <= lower <= upper <= Fraction(1)):
            raise ValueError("observation must satisfy 0 <= lower <= upper <= 1")
        object.__setattr__(self, "lower", lower)
        object.__setattr__(self, "upper", upper)

    @property
    def kind(self) -> str:
        return "marginal" if len(self.domains) == 1 else "joint"

    def describe(self) -> str:
        return (
            f"{self.kind} P({' & '.join(self.domains)} fail) "
            f"in [{self.lower}, {self.upper}]"
        )
