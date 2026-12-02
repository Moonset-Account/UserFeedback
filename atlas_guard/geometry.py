"""Exact rational geometry primitives for atlas layout verification.

Coordinate convention (documented contract):

* A mip level atlas has integer texel indices ``(x, y)`` with
  ``0 <= x < width`` and ``0 <= y < height``.
* In *center space*, texel ``(x, y)`` has center coordinate ``(x, y)``;
  the texel cell spans ``[x - 1/2, x + 1/2]`` in each axis.
* An affine map sends a rational sample coordinate ``q = (u, v)`` to a
  center-space point ``p = (px, py)``.
* Bilinear sampling at ``p`` uses the four adjacent texels
  ``(floor(px), floor(py))``, ``(floor(px)+1, floor(py))``,
  ``(floor(px), floor(py)+1)``, ``(floor(px)+1, floor(py)+1)`` with the
  standard bilinear weights.  A corner whose weight is exactly zero is not
  a read and is filtered out of ``Footprint.read_corners``.

All arithmetic uses :class:`fractions.Fraction`, so recomputed coordinates
and weights are exact and reproducible (no floating point drift).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterator, Sequence

Rat = Fraction


def rat(value: object) -> Rat:
    """Coerce int / str / Fraction / float-ish JSON value to an exact Fraction.

    Strings may be ``"3/4"`` or ``"0.5"``.  For JSON floats we stringify first
    so that ``0.1`` becomes ``Fraction("0.1") == 1/10`` rather than the binary
    approximation.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # pragma: no cover - defensive
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(str(value))
    if isinstance(value, str):
        return Fraction(value.strip())
    raise TypeError(f"cannot convert {value!r} to rational")


def frac_str(value: Rat) -> str:
    """Stable string rendering of a rational for JSON / trace output."""
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


@dataclass(frozen=True)
class Rect:
    """Integer-aligned axis rectangle covering texel cells ``[x, x+w) x [y, y+h)``."""

    x: int
    y: int
    w: int
    h: int

    def __post_init__(self) -> None:
        if not isinstance(self.x, int) or not isinstance(self.y, int):
            raise TypeError("Rect coordinates must be ints")
        if self.w <= 0 or self.h <= 0:
            raise ValueError(f"Rect size must be positive, got {self.w}x{self.h}")

    @property
    def x1(self) -> int:
        """Exclusive right edge (first column outside the rect)."""
        return self.x + self.w

    @property
    def y1(self) -> int:
        """Exclusive bottom edge."""
        return self.y + self.h

    @property
    def area(self) -> int:
        return self.w * self.h

    def contains_cell(self, cx: int, cy: int) -> bool:
        return self.x <= cx < self.x1 and self.y <= cy < self.y1

    def contains_rect(self, other: "Rect") -> bool:
        return (
            self.x <= other.x
            and self.y <= other.y
            and other.x1 <= self.x1
            and other.y1 <= self.y1
        )

    def intersects(self, other: "Rect") -> bool:
        return (
            self.x < other.x1
            and other.x < self.x1
            and self.y < other.y1
            and other.y < self.y1
        )

    def intersection(self, other: "Rect") -> "Rect | None":
        x0 = max(self.x, other.x)
        y0 = max(self.y, other.y)
        x1 = min(self.x1, other.x1)
        y1 = min(self.y1, other.y1)
        if x0 >= x1 or y0 >= y1:
            return None
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def intersects_cells(self, cells: Sequence[tuple[int, int]]) -> bool:
        return any(self.contains_cell(cx, cy) for cx, cy in cells)

    def cells(self) -> Iterator[tuple[int, int]]:
        for cy in range(self.y, self.y1):
            for cx in range(self.x, self.x1):
                yield cx, cy

    def edge_cells(self, side: str) -> list[tuple[int, int]]:
        """Cells of the boundary strip for ``side`` in reading order."""
        side = side.lower()
        if side == "left":
            return [(self.x, cy) for cy in range(self.y, self.y1)]
        if side == "right":
            return [(self.x1 - 1, cy) for cy in range(self.y, self.y1)]
        if side == "top":
            return [(cx, self.y) for cx in range(self.x, self.x1)]
        if side == "bottom":
            return [(cx, self.y1 - 1) for cx in range(self.x, self.x1)]
        raise ValueError(f"unknown side {side!r}")

    def shifted(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "Rect":
        return cls(
            int(data["x"]), int(data["y"]), int(data["w"]), int(data["h"])
        )


@dataclass(frozen=True)
class Affine2D:
    """2D affine map ``(px, py) = (a*u + b*v + e, c*u + d*v + f)``.

    Coefficients are exact rationals.  The common UV -> center-space map for
    a placement ``Rect`` is :meth:`uv_center_map`.
    """

    a: Rat
    b: Rat
    e: Rat
    c: Rat
    d: Rat
    f: Rat

    def __post_init__(self) -> None:
        object.__setattr__(self, "a", rat(self.a))
        object.__setattr__(self, "b", rat(self.b))
        object.__setattr__(self, "e", rat(self.e))
        object.__setattr__(self, "c", rat(self.c))
        object.__setattr__(self, "d", rat(self.d))
        object.__setattr__(self, "f", rat(self.f))

    @classmethod
    def create(
        cls,
        a: object = 1,
        b: object = 0,
        e: object = 0,
        c: object = 0,
        d: object = 1,
        f: object = 0,
    ) -> "Affine2D":
        return cls(rat(a), rat(b), rat(e), rat(c), rat(d), rat(f))

    @classmethod
    def identity(cls) -> "Affine2D":
        return cls(Rat(1), Rat(0), Rat(0), Rat(0), Rat(1), Rat(0))

    @classmethod
    def translate(cls, dx: object, dy: object) -> "Affine2D":
        return cls(Rat(1), Rat(0), rat(dx), Rat(0), Rat(1), rat(dy))

    @classmethod
    def uv_center_map(cls, rect: Rect) -> "Affine2D":
        """Map UV ``(u, v) in [0,1]^2`` to center space of ``rect``.

        ``u = 0`` lands on the left cell boundary (center coordinate
        ``rect.x - 1/2``) and ``u = 1`` on the right boundary
        (``rect.x + rect.w - 1/2``); ``u = (i + 1/2)/w`` lands on the center
        of local texel column ``i``.
        """
        return cls(
            Rat(rect.w),
            Rat(0),
            Rat(rect.x) - Rat(1, 2),
            Rat(0),
            Rat(rect.h),
            Rat(rect.y) - Rat(1, 2),
        )

    def apply(self, q: tuple[Rat, Rat]) -> tuple[Rat, Rat]:
        u, v = q
        px = self.a * u + self.b * v + self.e
        py = self.c * u + self.d * v + self.f
        return px, py

    def translated(self, dx: object, dy: object) -> "Affine2D":
        """Return a copy whose output is shifted by ``(dx, dy)``."""
        return Affine2D(
            self.a, self.b, self.e + rat(dx),
            self.c, self.d, self.f + rat(dy),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "a": frac_str(self.a), "b": frac_str(self.b), "e": frac_str(self.e),
            "c": frac_str(self.c), "d": frac_str(self.d), "f": frac_str(self.f),
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "Affine2D":
        return cls(
            data.get("a", 1), data.get("b", 0), data.get("e", 0),
            data.get("c", 0), data.get("d", 1), data.get("f", 0),
        )

    def formula(self, out_x: str = "px", out_y: str = "py",
                in_x: str = "u", in_y: str = "v") -> str:
        def term(coef: Rat, var: str) -> str:
            if coef == 0:
                return ""
            if coef == 1:
                return var
            if coef == -1:
                return f"-{var}"
            return f"{frac_str(coef)}*{var}"

        def expr(coefs: tuple[Rat, Rat, Rat], vars_: tuple[str, str]) -> str:
            parts = [t for t in (
                term(coefs[0], vars_[0]), term(coefs[1], vars_[1])
            ) if t]
            const = coefs[2]
            if not parts:
                return frac_str(const)
            text = " + ".join(parts)
            if const > 0:
                text += f" + {frac_str(const)}"
            elif const < 0:
                text += f" - {frac_str(-const)}"
            return text

        fx = expr((self.a, self.b, self.e), (in_x, in_y))
        fy = expr((self.c, self.d, self.f), (in_x, in_y))
        return f"{out_x} = {fx}; {out_y} = {fy}"


@dataclass(frozen=True)
class Corner:
    """One of the four bilinear neighbor texels."""

    label: str  # "00" | "10" | "01" | "11"
    cell: tuple[int, int]
    weight: Rat

    @property
    def is_read(self) -> bool:
        """Zero-weight corners do not count as reads."""
        return self.weight > 0


@dataclass(frozen=True)
class Footprint:
    """Exact bilinear footprint at a center-space point."""

    px: Rat
    py: Rat
    x0: int
    y0: int
    x1: int
    y1: int
    fx: Rat
    fy: Rat
    corners: tuple[Corner, Corner, Corner, Corner] = field(compare=False)

    @property
    def read_corners(self) -> tuple[Corner, ...]:
        return tuple(c for c in self.corners if c.is_read)

    @property
    def weight_sum(self) -> Rat:
        return sum((c.weight for c in self.corners), Rat(0))

    def trace(self, coord: tuple[Rat, Rat] | None = None,
              affine: Affine2D | None = None) -> list[str]:
        """Human-readable exact recomputation steps."""
        lines: list[str] = []
        if coord is not None:
            lines.append(
                f"采样有理坐标 (u, v) = ({frac_str(coord[0])}, "
                f"{frac_str(coord[1])})"
            )
        if affine is not None:
            lines.append("仿射映射: " + affine.formula())
            px, py = (affine.apply(coord) if coord is not None
                      else (self.px, self.py))
            lines.append(
                f"映射到纹素中心坐标: (px, py) = "
                f"({frac_str(px)}, {frac_str(py)})"
            )
        else:
            lines.append(
                f"纹素中心坐标 (px, py) = ({frac_str(self.px)}, "
                f"{frac_str(self.py)})"
            )
        lines.append(
            f"x0=floor(px)={self.x0}, y0=floor(py)={self.y0}; "
            f"fx=px-x0={frac_str(self.fx)}, fy=py-y0={frac_str(self.fy)}"
        )
        for c in self.corners:
            state = "读取" if c.is_read else "权重为零，不读取"
            lines.append(
                f"  角点{c.label}: 纹素 {c.cell} 权重 "
                f"{frac_str(c.weight)} ({state})"
            )
        return lines


def bilinear_footprint(px: Rat, py: Rat) -> Footprint:
    """Compute the four adjacent texels and exact bilinear weights."""
    px = rat(px)
    py = rat(py)
    x0 = math.floor(px)
    y0 = math.floor(py)
    fx = px - x0
    fy = py - y0
    x1, y1 = x0 + 1, y0 + 1

    w00 = (1 - fx) * (1 - fy)
    w10 = fx * (1 - fy)
    w01 = (1 - fx) * fy
    w11 = fx * fy

    corners = (
        Corner("00", (x0, y0), w00),
        Corner("10", (x1, y0), w10),
        Corner("01", (x0, y1), w01),
        Corner("11", (x1, y1), w11),
    )
    return Footprint(px, py, x0, y0, x1, y1, fx, fy, corners)


def clamp_cell_to_rect(cell: tuple[int, int], rect: Rect) -> tuple[int, int]:
    """Clamp a raw neighbor index into a texture rect's cell range."""
    cx, cy = cell
    return (
        min(max(cx, rect.x), rect.x1 - 1),
        min(max(cy, rect.y), rect.y1 - 1),
    )


def repeat_cell_to_rect(cell: tuple[int, int], rect: Rect) -> tuple[int, int]:
    """Wrap a raw neighbor index periodically inside the rect."""
    cx, cy = cell
    lx = (cx - rect.x) % rect.w
    ly = (cy - rect.y) % rect.h
    return rect.x + lx, rect.y + ly


def mirror_cell_to_rect(cell: tuple[int, int], rect: Rect) -> tuple[int, int]:
    """Mirror (reflect) a raw neighbor index across the rect edges."""

    def mirror_local(k: int, size: int) -> int:
        if size == 1:
            return 0
        period = 2 * (size - 1)
        m = k % period
        if m >= size:
            m = period - m
        return m

    cx, cy = cell
    return (
        rect.x + mirror_local(cx - rect.x, rect.w),
        rect.y + mirror_local(cy - rect.y, rect.h),
    )
