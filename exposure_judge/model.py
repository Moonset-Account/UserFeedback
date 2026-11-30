"""Data model for the two-exposure film-review problem.

Domain summary
--------------
One sealed negative was read twice at different exposures.  Every pixel has a
single 12-bit *original* value ``x`` in ``[domain_low, domain_high]`` (default
``[0, 4095]``).  Each reading belongs to an *exposure group*; a group picks
exactly one parameter pair ``(gain a, bias b)`` from its own finite candidate
list, and that same pair is used for every pixel the group read.

The request supplies one rounding rule and one pair of clamp thresholds
(``black``, ``white``) for the whole negative.  A group holding ``(a, b)``
renders an original ``x`` as

    observed = clamp(round(a * x + b), black, white)

Pixels of the *overlap calibration region* carry readings from more than one
group, and all of those readings must be explained by the **same** original
value.  Some originals are already known exactly; the rest are free.

The library answers, for each pending pixel pair, whether the two originals
must be equal, must differ, or both remain possible after every
calibration-consistent parameter assignment has been retained.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping, Sequence

from .rounding import ROUNDING_RULES

DOMAIN_LOW = 0
DOMAIN_HIGH = 4095


class ExposureModelError(ValueError):
    """Raised when the problem description is internally inconsistent."""


def _exact(value, label: str) -> Fraction:
    """Convert ``value`` to an exact Fraction, refusing lossy float input."""

    if isinstance(value, bool):
        raise ExposureModelError(f"{label} must be a number, got a bool")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError) as exc:
            raise ExposureModelError(f"invalid {label} {value!r}") from exc
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ExposureModelError(f"{label} must be finite, got {value!r}")
        # Use the shortest decimal text so 0.1 becomes 1/10 rather than the
        # nearest binary fraction.  Callers wanting exact ratios should pass
        # Fraction or an "a/b" string.
        return Fraction(str(value))
    raise ExposureModelError(f"unsupported {label} value {value!r}")


@dataclass(frozen=True)
class ParameterChoice:
    """One admissible ``(gain, bias)`` pair for a group."""

    gain: object
    bias: object = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "gain", _exact(self.gain, "gain"))
        object.__setattr__(self, "bias", _exact(self.bias, "bias"))

    def apply(self, original: int) -> Fraction:
        """Return ``gain * original + bias`` as an exact rational."""

        return self.gain * original + self.bias

    def as_tuple(self) -> tuple[Fraction, Fraction]:
        return (self.gain, self.bias)

    def describe(self) -> str:
        return f"(gain={self.gain}, bias={self.bias})"


@dataclass(frozen=True)
class Observation:
    """One recorded reading: a pixel, its group, and the integer grey value."""

    cell: str
    group: str
    value: int

    def __post_init__(self) -> None:
        if not isinstance(self.cell, str) or not self.cell:
            raise ExposureModelError("cell names must be non-empty strings")
        if not isinstance(self.group, str) or not self.group:
            raise ExposureModelError("group names must be non-empty strings")
        if not isinstance(self.value, int) or isinstance(self.value, bool):
            raise ExposureModelError(
                f"reading of group {self.group!r} on cell {self.cell!r} must "
                f"be an int, got {type(self.value).__name__}"
            )

    def key(self) -> tuple[str, str]:
        return (self.cell, self.group)


@dataclass
class Puzzle:
    """A complete description of the sealed-negative review problem."""

    groups: Mapping[str, Sequence[ParameterChoice]]
    observations: Sequence[Observation]
    pairs: Sequence[tuple[str, str]]
    rounding: str = "half_up"
    black: int = 0
    white: int = 4095
    known_originals: Mapping[str, int] = field(default_factory=dict)
    domain_low: int = DOMAIN_LOW
    domain_high: int = DOMAIN_HIGH

    def __post_init__(self) -> None:
        if not isinstance(self.groups, Mapping):
            raise ExposureModelError("groups must be a mapping")
        self.groups = {
            name: tuple(candidates) for name, candidates in self.groups.items()
        }
        self.observations = list(self.observations)
        self.pairs = [tuple(pair) for pair in self.pairs]  # type: ignore[misc]
        self.known_originals = dict(self.known_originals)
        self._validate()

    # -- validation -----------------------------------------------------
    def _validate(self) -> None:
        if self.rounding not in ROUNDING_RULES:
            raise ExposureModelError(
                f"unknown rounding rule {self.rounding!r}; "
                f"expected one of {ROUNDING_RULES}"
            )
        for label, bound in (
            ("domain_low", self.domain_low),
            ("domain_high", self.domain_high),
            ("black", self.black),
            ("white", self.white),
        ):
            if not isinstance(bound, int) or isinstance(bound, bool):
                raise ExposureModelError(f"{label} must be an int, got {bound!r}")
        if self.domain_low > self.domain_high:
            raise ExposureModelError(
                f"empty original domain [{self.domain_low}, {self.domain_high}]"
            )
        if self.black > self.white:
            raise ExposureModelError(
                f"black threshold {self.black} exceeds white threshold {self.white}"
            )
        if not self.groups:
            raise ExposureModelError("at least one exposure group is required")

        for name, candidates in self.groups.items():
            if not isinstance(name, str) or not name:
                raise ExposureModelError("group names must be non-empty strings")
            if not candidates:
                raise ExposureModelError(
                    f"group {name!r} must declare at least one candidate"
                )
            seen: set[tuple[Fraction, Fraction]] = set()
            for candidate in candidates:
                if not isinstance(candidate, ParameterChoice):
                    raise ExposureModelError(
                        f"group {name!r} lists a non-ParameterChoice "
                        f"candidate: {candidate!r}"
                    )
                if candidate.as_tuple() in seen:
                    raise ExposureModelError(
                        f"group {name!r} lists duplicate candidate "
                        f"{candidate.describe()}"
                    )
                seen.add(candidate.as_tuple())

        seen_keys: set[tuple[str, str]] = set()
        observed_cells: set[str] = set()
        observed_groups: set[str] = set()
        for obs in self.observations:
            if obs.group not in self.groups:
                raise ExposureModelError(
                    f"observation on cell {obs.cell!r} names unknown group "
                    f"{obs.group!r}"
                )
            if not self.black <= obs.value <= self.white:
                raise ExposureModelError(
                    f"reading {obs.value} on cell {obs.cell!r} lies outside the "
                    f"clamp window [{self.black}, {self.white}]; no original can "
                    "produce it"
                )
            key = obs.key()
            if key in seen_keys:
                raise ExposureModelError(
                    f"cell {obs.cell!r} carries two readings for group "
                    f"{obs.group!r}; a group reads a pixel once"
                )
            seen_keys.add(key)
            observed_cells.add(obs.cell)
            observed_groups.add(obs.group)

        for name in self.groups:
            if name not in observed_groups:
                raise ExposureModelError(
                    f"group {name!r} has no observations; a group without "
                    "readings constrains nothing, so drop it or attach its "
                    "readings"
                )

        for cell, value in self.known_originals.items():
            if not isinstance(cell, str) or not cell:
                raise ExposureModelError(
                    f"known-original cell name must be a string, got {cell!r}"
                )
            if not isinstance(value, int) or isinstance(value, bool):
                raise ExposureModelError(
                    f"known original of cell {cell!r} must be an int"
                )
            if not self.domain_low <= value <= self.domain_high:
                raise ExposureModelError(
                    f"known original {value} of cell {cell!r} lies outside "
                    f"[{self.domain_low}, {self.domain_high}]"
                )
            if cell not in observed_cells:
                raise ExposureModelError(
                    f"known original supplied for cell {cell!r} which has no "
                    "observations"
                )

        for pair in self.pairs:
            if len(pair) != 2:
                raise ExposureModelError(
                    f"pixel pair must have exactly two cells: {pair!r}"
                )
            if pair[0] == pair[1]:
                raise ExposureModelError(
                    f"pixel pair {pair!r} names the same cell twice"
                )
            for cell in pair:
                if cell not in observed_cells:
                    raise ExposureModelError(
                        f"pixel pair refers to cell {cell!r} with no observations"
                    )

    # -- accessors ------------------------------------------------------
    def readings_of(self, cell: str) -> dict[str, int]:
        return {
            obs.group: obs.value
            for obs in self.observations
            if obs.cell == cell
        }

    def cells(self) -> list[str]:
        order: dict[str, None] = {}
        for obs in self.observations:
            order.setdefault(obs.cell, None)
        return list(order)
