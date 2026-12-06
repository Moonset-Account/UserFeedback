"""Data model for the steady-state gateway capacity estimator.

All rates and costs are exact rationals (``fractions.Fraction``); floats are
rejected so that every result is reproducible bit-for-bit.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Union

Number = Union[int, str, Fraction]

NORMAL = "normal"
EMERGENCY = "emergency"
_KINDS = (NORMAL, EMERGENCY)


def as_fraction(value: Number) -> Fraction:
    """Coerce an exact rational (int, str or Fraction) to ``Fraction``."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise TypeError("boolean is not a valid rational rate")
    if isinstance(value, float):
        raise TypeError(
            "rates must be exact rationals (int, str or Fraction), not float"
        )
    return Fraction(value)


@dataclass(frozen=True)
class RequestClass:
    """One class of requests.

    ``arrival_rate`` / ``service_rate`` are the Poisson arrival rate and the
    exponential service rate (exact rationals).  Each in-flight request holds
    ``connections`` connections and ``slots`` compute slots simultaneously.
    ``kind`` is ``NORMAL`` (must leave the emergency headroom free on
    admission) or ``EMERGENCY`` (may use the full capacity).
    """

    name: str
    arrival_rate: Fraction
    service_rate: Fraction
    connections: int
    slots: int
    kind: str = NORMAL

    def __init__(
        self,
        name: str,
        arrival_rate: Number,
        service_rate: Number,
        connections: int,
        slots: int,
        kind: str = NORMAL,
    ) -> None:
        arrival = as_fraction(arrival_rate)
        service = as_fraction(service_rate)
        connections = int(connections)
        slots = int(slots)
        if arrival < 0:
            raise ValueError(f"{name}: arrival_rate must be >= 0")
        if service <= 0:
            raise ValueError(f"{name}: service_rate must be > 0")
        if connections < 0 or slots < 0:
            raise ValueError(f"{name}: resource requirements must be >= 0")
        if connections == 0 and slots == 0:
            raise ValueError(f"{name}: a class must hold at least one resource")
        if kind not in _KINDS:
            raise ValueError(f"{name}: kind must be one of {_KINDS}")
        object.__setattr__(self, "name", str(name))
        object.__setattr__(self, "arrival_rate", arrival)
        object.__setattr__(self, "service_rate", service)
        object.__setattr__(self, "connections", connections)
        object.__setattr__(self, "slots", slots)
        object.__setattr__(self, "kind", kind)

    @property
    def offered_load(self) -> Fraction:
        """Offered load lambda / mu (Erlangs)."""
        return self.arrival_rate / self.service_rate


@dataclass(frozen=True)
class Headroom:
    """Emergency headroom that normal requests must leave free on admission."""

    connections: int = 0
    slots: int = 0

    def __post_init__(self) -> None:
        if self.connections < 0 or self.slots < 0:
            raise ValueError("headroom must be >= 0")


@dataclass(frozen=True)
class Capacity:
    """A candidate gateway capacity: connection count, compute slots, cost."""

    connections: int
    slots: int
    cost: Fraction
    label: str = ""

    def __init__(
        self,
        connections: int,
        slots: int,
        cost: Number,
        label: str = "",
    ) -> None:
        connections = int(connections)
        slots = int(slots)
        cost = as_fraction(cost)
        if connections <= 0 or slots <= 0:
            raise ValueError("capacity dimensions must be > 0")
        if cost < 0:
            raise ValueError("cost must be >= 0")
        object.__setattr__(self, "connections", connections)
        object.__setattr__(self, "slots", slots)
        object.__setattr__(self, "cost", cost)
        object.__setattr__(self, "label", str(label))
