"""Exact geometry primitives for the forensic landmark review library.

The library uses :class:`fractions.Fraction` for scales, translations and
errors.  Input landmark readings are integers; using rational arithmetic keeps
the reported transforms and boundary checks reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from numbers import Rational
from typing import Any, Iterable, Mapping, Sequence, Union

RationalLike = Union[int, Fraction, str, Rational, float]
Coordinate3 = tuple[int, int, int]


def as_fraction(value: RationalLike) -> Fraction:
    """Convert a rational specification to an exact :class:`Fraction`.

    Strings may be ``"3/2"`` or ``"1.5"``.  Floating point values are interpreted
    through their shortest decimal spelling so that callers writing ``1.5`` get
    the intended rational rather than its binary representation.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # pragma: no cover - defensive
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value.strip())
    if isinstance(value, Rational):
        return Fraction(value.numerator, value.denominator)
    if isinstance(value, float):
        return Fraction(str(value))
    raise TypeError(f"cannot convert {value!r} to a rational number")


def rational_tuple(values: Sequence[RationalLike], name: str) -> tuple[Fraction, ...]:
    result = tuple(as_fraction(v) for v in values)
    if not result:
        raise ValueError(f"{name} must contain at least one value")
    return result


@dataclass(frozen=True)
class Point:
    """A labelled landmark with integer scanner readings."""

    label: str
    x: int
    y: int
    z: int

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not self.label:
            raise ValueError("point label must be a non-empty string")
        for axis, value in (("x", self.x), ("y", self.y), ("z", self.z)):
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"point {axis} must be an integer, got {type(value).__name__}")

    @property
    def coords(self) -> Coordinate3:
        return (self.x, self.y, self.z)

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "x": self.x, "y": self.y, "z": self.z}


PointLike = Union[Point, Mapping[str, Any], Sequence[Any]]


def coerce_point(value: PointLike) -> Point:
    """Normalize a :class:`Point`, mapping, or ``(label, x, y, z)`` sequence."""
    if isinstance(value, Point):
        return value
    if isinstance(value, Mapping):
        label = value.get("label")
        if label is None:
            raise ValueError("mapping point requires a 'label'")
        coords = value.get("coords", value.get("coordinates"))
        if coords is not None:
            x, y, z = coords
        else:
            try:
                x, y, z = value["x"], value["y"], value["z"]
            except KeyError as exc:
                raise ValueError("mapping point requires x, y and z") from exc
        return Point(str(label), int(x), int(y), int(z))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) == 4 and isinstance(value[0], str):
            label, x, y, z = value
            return Point(label, int(x), int(y), int(z))
        if len(value) == 2 and isinstance(value[0], str):
            label, coords = value
            x, y, z = coords
            return Point(label, int(x), int(y), int(z))
    raise TypeError(f"unsupported point representation: {value!r}")


def coerce_points(values: Iterable[PointLike]) -> tuple[Point, ...]:
    return tuple(coerce_point(v) for v in values)


@dataclass(frozen=True)
class AxisMap:
    """A signed coordinate-axis permutation.

    For output axis ``k``, the mapped coordinate is
    ``signs[k] * coordinates[perm[k]]``.  Thus ``perm`` is the source-axis
    index selected by each output axis.  There are 6 permutations and 8 sign
    choices, giving the 48 calibrated axis maps.
    """

    perm: tuple[int, int, int]
    signs: tuple[int, int, int] = (1, 1, 1)

    def __post_init__(self) -> None:
        perm = tuple(int(v) for v in self.perm)  # type: ignore[assignment]
        signs = tuple(int(v) for v in self.signs)  # type: ignore[assignment]
        if len(perm) != 3 or sorted(perm) != [0, 1, 2]:
            raise ValueError("perm must be a permutation of (0, 1, 2)")
        if len(signs) != 3 or any(s not in (-1, 1) for s in signs):
            raise ValueError("signs must contain exactly three values from {-1, 1}")
        object.__setattr__(self, "perm", perm)
        object.__setattr__(self, "signs", signs)

    @staticmethod
    def permutation_sign(perm: Sequence[int]) -> int:
        inversions = sum(perm[i] > perm[j] for i in range(len(perm)) for j in range(i + 1, len(perm)))
        return -1 if inversions % 2 else 1

    @property
    def determinant(self) -> int:
        """Determinant of the corresponding orthogonal matrix."""
        return self.permutation_sign(self.perm) * self.signs[0] * self.signs[1] * self.signs[2]

    @property
    def chirality(self) -> str:
        """``"preserved"`` for determinant +1 and ``"mirrored"`` for -1."""
        return "preserved" if self.determinant == 1 else "mirrored"

    def map_coordinates(self, coords: Coordinate3, scale: Fraction) -> tuple[Fraction, Fraction, Fraction]:
        return tuple(
            scale * self.signs[k] * Fraction(coords[self.perm[k]])
            for k in range(3)
        )  # type: ignore[return-value]

    @classmethod
    def all_maps(cls) -> tuple["AxisMap", ...]:
        from itertools import permutations, product

        return tuple(
            cls(perm=perm, signs=signs)
            for perm in permutations((0, 1, 2))
            for signs in product((-1, 1), repeat=3)
        )

    @classmethod
    def identity(cls) -> "AxisMap":
        return cls((0, 1, 2), (1, 1, 1))

    def to_dict(self) -> dict[str, Any]:
        return {"perm": list(self.perm), "signs": list(self.signs)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AxisMap":
        return cls(tuple(data["perm"]), tuple(data["signs"]))


@dataclass(frozen=True)
class Transform:
    """A complete recomputable source-to-target transform ``y = s Q x + t``."""

    axis_map: AxisMap
    scale: Fraction
    translation: tuple[Fraction, Fraction, Fraction]

    def __post_init__(self) -> None:
        scale = as_fraction(self.scale)
        translation = tuple(as_fraction(v) for v in self.translation)  # type: ignore[assignment]
        if len(translation) != 3:
            raise ValueError("translation must have three components")
        object.__setattr__(self, "scale", scale)
        object.__setattr__(self, "translation", translation)

    def apply(self, point: Point | Coordinate3 | Mapping[str, Any]) -> tuple[Fraction, Fraction, Fraction]:
        if isinstance(point, Point):
            coords = point.coords
        elif isinstance(point, Mapping):
            coords = coerce_point(point).coords
        else:
            coords = (int(point[0]), int(point[1]), int(point[2]))  # type: ignore[index]
        mapped = self.axis_map.map_coordinates(coords, self.scale)
        return tuple(mapped[k] + self.translation[k] for k in range(3))  # type: ignore[return-value]

    def residuals(
        self, source: Point | Coordinate3, target: Point | Coordinate3
    ) -> tuple[Fraction, Fraction, Fraction]:
        predicted = self.apply(source)
        if isinstance(target, Point):
            target_coords = target.coords
        else:
            target_coords = (int(target[0]), int(target[1]), int(target[2]))  # type: ignore[index]
        return tuple(Fraction(target_coords[k]) - predicted[k] for k in range(3))  # type: ignore[return-value]

    def absolute_residuals(
        self, source: Point | Coordinate3, target: Point | Coordinate3
    ) -> tuple[Fraction, Fraction, Fraction]:
        return tuple(abs(v) for v in self.residuals(source, target))

    def max_error(self, source: Point | Coordinate3, target: Point | Coordinate3) -> Fraction:
        return max(self.absolute_residuals(source, target))

    @property
    def chirality(self) -> str:
        return self.axis_map.chirality

    @property
    def determinant(self) -> int:
        return self.axis_map.determinant

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": "y = scale * signed_axis_permutation * x + translation",
            "chirality": self.chirality,
            "determinant": self.determinant,
            "axis_map": self.axis_map.to_dict(),
            "scale": str(self.scale),
            "translation": [str(v) for v in self.translation],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Transform":
        return cls(
            axis_map=AxisMap.from_dict(data["axis_map"]),
            scale=as_fraction(data["scale"]),
            translation=tuple(as_fraction(v) for v in data["translation"]),
        )

    def recompute_check(
        self,
        source: Point,
        target: Point,
        tolerances: Sequence[RationalLike],
    ) -> bool:
        """Return whether one labelled pair satisfies this transform and tolerances."""
        tol = rational_tuple(tolerances, "tolerances")
        errors = self.absolute_residuals(source, target)
        return all(errors[k] <= tol[k] for k in range(3))
