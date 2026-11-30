"""Exact planar geometry for offline redaction acceptance.

Everything is computed with :class:`fractions.Fraction`, so there is no
floating point drift.  The datasets described by the task live on an integer
grid: rectangles have integer corners and every transform keeps integer
coordinates integral.  Rotations are therefore restricted to multiples of 90
degrees, which is what a page grid can express exactly.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Sequence

__all__ = [
    "GeometryError",
    "as_fraction",
    "Rect",
    "Affine",
    "subtract",
    "subtract_many",
    "total_area",
    "is_integral",
]

FractionLike = int | float | str | Fraction


class GeometryError(ValueError):
    """Raised when a geometric input is malformed or cannot be represented."""


def as_fraction(value: object, *, where: str = "value") -> Fraction:
    """Coerce a JSON number/string into an exact Fraction.

    Floats are accepted only as their exact decimal spelling, e.g. ``0.5``
    becomes ``1/2`` rather than the nearest binary float.
    """
    if isinstance(value, bool):
        raise GeometryError(f"{where}: booleans are not numbers")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise GeometryError(f"{where}: {value!r} is not a finite number")
        return Fraction(str(value))
    if isinstance(value, str):
        try:
            return Fraction(value.strip())
        except (ValueError, ZeroDivisionError) as exc:
            raise GeometryError(f"{where}: {value!r} is not a number") from exc
    raise GeometryError(f"{where}: expected a number, got {type(value).__name__}")


def is_integral(value: Fraction) -> bool:
    return value.denominator == 1


@dataclass(frozen=True)
class Rect:
    """Axis-aligned rectangle ``(x, y, w, h)`` with ``w, h >= 0``."""

    x: Fraction
    y: Fraction
    w: Fraction
    h: Fraction

    def __post_init__(self) -> None:
        for name in ("x", "y", "w", "h"):
            object.__setattr__(self, name, as_fraction(getattr(self, name), where=f"rect.{name}"))
        if self.w < 0 or self.h < 0:
            raise GeometryError(f"rect has negative extent: w={self.w}, h={self.h}")

    # -- constructors -------------------------------------------------
    @classmethod
    def of(cls, x: object, y: object, w: object, h: object) -> "Rect":
        return cls(x, y, w, h)  # type: ignore[arg-type]

    @classmethod
    def from_sequence(cls, seq: object, *, where: str = "rect") -> "Rect":
        if not isinstance(seq, (list, tuple)) or len(seq) != 4:
            raise GeometryError(f"{where}: expected [x, y, w, h], got {seq!r}")
        return cls(seq[0], seq[1], seq[2], seq[3])  # type: ignore[arg-type]

    # -- derived values -----------------------------------------------
    @property
    def right(self) -> Fraction:
        return self.x + self.w

    @property
    def bottom(self) -> Fraction:
        return self.y + self.h

    @property
    def area(self) -> Fraction:
        return self.w * self.h

    @property
    def is_empty(self) -> bool:
        return self.w == 0 or self.h == 0

    def as_list(self) -> list[Fraction]:
        return [self.x, self.y, self.w, self.h]

    def sort_key(self) -> tuple[Fraction, Fraction, Fraction, Fraction]:
        return (self.y, self.x, self.h, self.w)

    # -- predicates ----------------------------------------------------
    def intersect(self, other: "Rect") -> "Rect | None":
        """Positive-area intersection, or ``None`` when they only touch."""
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return None
        return Rect(left, top, right - left, bottom - top)

    def overlaps(self, other: "Rect") -> bool:
        return self.intersect(other) is not None

    def touches(self, other: "Rect") -> bool:
        """Closed-set intersection: touching edges count as contact."""
        return (
            max(self.x, other.x) <= min(self.right, other.right)
            and max(self.y, other.y) <= min(self.bottom, other.bottom)
        )

    def contains(self, other: "Rect") -> bool:
        return (
            self.x <= other.x
            and self.y <= other.y
            and self.right >= other.right
            and self.bottom >= other.bottom
        )


@dataclass(frozen=True)
class Affine:
    """Affine map ``(x, y) -> (a*x + c*y + e, b*x + d*y + f)``.

    This is the PDF matrix convention; ``p @ q`` means "apply ``q`` first,
    then ``p``".
    """

    a: Fraction
    b: Fraction
    c: Fraction
    d: Fraction
    e: Fraction
    f: Fraction

    def __post_init__(self) -> None:
        for name in ("a", "b", "c", "d", "e", "f"):
            object.__setattr__(self, name, as_fraction(getattr(self, name), where=f"matrix.{name}"))

    # -- constructors -------------------------------------------------
    @classmethod
    def identity(cls) -> "Affine":
        return cls(1, 0, 0, 1, 0, 0)

    @classmethod
    def translate(cls, dx: object, dy: object) -> "Affine":
        return cls(1, 0, 0, 1, as_fraction(dx), as_fraction(dy))

    @classmethod
    def scale(cls, sx: object = 1, sy: object | None = None) -> "Affine":
        sx_f = as_fraction(sx)
        sy_f = sx_f if sy is None else as_fraction(sy)
        return cls(sx_f, 0, 0, sy_f, 0, 0)

    @classmethod
    def from_sequence(cls, seq: object, *, where: str = "matrix") -> "Affine":
        if not isinstance(seq, (list, tuple)) or len(seq) != 6:
            raise GeometryError(f"{where}: expected [a, b, c, d, e, f], got {seq!r}")
        return cls(seq[0], seq[1], seq[2], seq[3], seq[4], seq[5])  # type: ignore[arg-type]

    @classmethod
    def rotate_quarter(cls, degrees: object, around: Sequence[object] | None = None) -> "Affine":
        """Rotation by a multiple of 90 degrees, optionally about a pivot."""
        deg = as_fraction(degrees)
        if deg.denominator != 1 or int(deg) % 90 != 0:
            raise GeometryError(
                f"rotation must be a multiple of 90 degrees on the integer grid, got {degrees!r}"
            )
        quarter = (int(deg) // 90) % 4
        base = {
            0: cls(1, 0, 0, 1, 0, 0),
            1: cls(0, 1, -1, 0, 0, 0),
            2: cls(-1, 0, 0, -1, 0, 0),
            3: cls(0, -1, 1, 0, 0, 0),
        }[quarter]
        if around is None:
            return base
        if len(around) != 2:
            raise GeometryError(f"rotation pivot must be [x, y], got {around!r}")
        cx, cy = as_fraction(around[0]), as_fraction(around[1])
        return cls.translate(cx, cy) @ base @ cls.translate(-cx, -cy)

    # -- application ---------------------------------------------------
    def apply(self, x: Fraction, y: Fraction) -> tuple[Fraction, Fraction]:
        return (self.a * x + self.c * y + self.e, self.b * x + self.d * y + self.f)

    def __matmul__(self, other: "Affine") -> "Affine":
        """``self @ other`` == apply ``other``, then ``self``."""
        if not isinstance(other, Affine):
            return NotImplemented
        p, q = self, other
        return Affine(
            p.a * q.a + p.c * q.b,
            p.b * q.a + p.d * q.b,
            p.a * q.c + p.c * q.d,
            p.b * q.c + p.d * q.d,
            p.a * q.e + p.c * q.f + p.e,
            p.b * q.e + p.d * q.f + p.f,
        )

    def transform_rect(self, rect: Rect) -> Rect:
        """Axis-aligned bounding box of the transformed rectangle."""
        xs: list[Fraction] = []
        ys: list[Fraction] = []
        for px, py in (
            (rect.x, rect.y),
            (rect.right, rect.y),
            (rect.x, rect.bottom),
            (rect.right, rect.bottom),
        ):
            tx, ty = self.apply(px, py)
            xs.append(tx)
            ys.append(ty)
        return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def determinants(self) -> tuple[Fraction, Fraction]:
        return (self.a * self.d - self.b * self.c, self.a * self.d - self.b * self.c)

    @property
    def determinant(self) -> Fraction:
        return self.a * self.d - self.b * self.c

    def is_identity(self) -> bool:
        return (
            self.a == 1
            and self.b == 0
            and self.c == 0
            and self.d == 1
            and self.e == 0
            and self.f == 0
        )

    def as_list(self) -> list[Fraction]:
        return [self.a, self.b, self.c, self.d, self.e, self.f]

    def is_integral(self) -> bool:
        return all(is_integral(v) for v in (self.a, self.b, self.c, self.d, self.e, self.f))


# -- rectangle arithmetic ------------------------------------------------


def subtract(rect: Rect, cutter: Rect) -> list[Rect]:
    """Return ``rect`` minus the positive-area overlap with ``cutter``."""
    overlap = rect.intersect(cutter)
    if overlap is None:
        return [rect]
    parts: list[Rect] = []
    if overlap.x > rect.x:
        parts.append(Rect(rect.x, rect.y, overlap.x - rect.x, rect.h))
    if overlap.right < rect.right:
        parts.append(Rect(overlap.right, rect.y, rect.right - overlap.right, rect.h))
    if overlap.y > rect.y:
        parts.append(Rect(overlap.x, rect.y, overlap.w, overlap.y - rect.y))
    if overlap.bottom < rect.bottom:
        parts.append(Rect(overlap.x, overlap.bottom, overlap.w, rect.bottom - overlap.bottom))
    return [p for p in parts if not p.is_empty]


def subtract_many(rect: Rect, cutters: Iterable[Rect]) -> list[Rect]:
    remaining = [rect]
    for cutter in cutters:
        next_remaining: list[Rect] = []
        for piece in remaining:
            next_remaining.extend(subtract(piece, cutter))
        remaining = next_remaining
        if not remaining:
            break
    return sorted(remaining, key=Rect.sort_key)


def total_area(rects: Iterable[Rect]) -> Fraction:
    return sum((r.area for r in rects), Fraction(0))
