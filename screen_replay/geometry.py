"""Integer pixel, axis-aligned geometry primitives.

All rectangles follow the screen-coordinate convention used by the sealed
records: ``x``/``y`` is the top-left corner, widths and heights are
non-negative integer pixel counts.  Rectangles are half-open along both axes
(``x <= px < x + width``), which makes tiling arithmetic exact.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Rect:
    """An immutable axis-aligned rectangle in integer pixel coordinates."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if not isinstance(self.x, int) or not isinstance(self.y, int):
            raise TypeError("rect coordinates must be integers")
        if not isinstance(self.width, int) or not isinstance(self.height, int):
            raise TypeError("rect dimensions must be integers")
        if self.width < 0 or self.height < 0:
            raise ValueError("rect dimensions must be non-negative")

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def is_empty(self) -> bool:
        return self.width == 0 or self.height == 0

    def contains(self, px: float, py: float) -> bool:
        """Half-open point containment."""
        return self.x <= px < self.right and self.y <= py < self.bottom

    def intersects(self, other: "Rect") -> bool:
        if self.is_empty or other.is_empty:
            return False
        return (
            self.x < other.right
            and other.x < self.right
            and self.y < other.bottom
            and other.y < self.bottom
        )

    def intersection(self, other: "Rect") -> "Rect | None":
        """Return the overlap rectangle, or ``None`` when they do not overlap."""
        x1 = max(self.x, other.x)
        y1 = max(self.y, other.y)
        x2 = min(self.right, other.right)
        y2 = min(self.bottom, other.bottom)
        if x1 >= x2 or y1 >= y2:
            return None
        return Rect(x1, y1, x2 - x1, y2 - y1)

    def to_dict(self) -> dict:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Rect":
        if not isinstance(data, dict):
            raise ReplayError("rect must be an object")
        try:
            return cls(
                x=int(data["x"]),
                y=int(data["y"]),
                width=int(data["width"]),
                height=int(data["height"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ReplayError(f"invalid rect record {data!r}: {exc}") from exc


class ReplayError(ValueError):
    """Raised when sealed input records are malformed or inconsistent."""


def union_bounds(rects: Iterable[Rect]) -> Rect | None:
    """Bounding rectangle of *rects* (works for disjoint monitor sets too)."""
    rects = list(rects)
    if not rects:
        return None
    return Rect(
        min(r.x for r in rects),
        min(r.y for r in rects),
        max(r.right for r in rects) - min(r.x for r in rects),
        max(r.bottom for r in rects) - min(r.y for r in rects),
    )


def visible_area(
    content_rect: Rect,
    monitor_rects: Sequence[Rect],
    occluder_rects: Sequence[Rect],
) -> int:
    """Visible pixel area of *content_rect*.

    The content is first intersected with the union of all monitor
    rectangles (parts outside every display have no pixels), then every
    remaining pixel covered by an opaque occluder is subtracted.

    The computation uses coordinate compression: the arrangement of all
    rectangle edges partitions the plane into uniform rectangular cells, so
    each cell is either entirely visible or entirely hidden/on-screen.
    """
    if content_rect.is_empty or not monitor_rects:
        return 0
    if not any(content_rect.intersects(m) for m in monitor_rects):
        return 0

    xs = {content_rect.x, content_rect.right}
    ys = {content_rect.y, content_rect.bottom}
    for rect in list(monitor_rects) + list(occluder_rects):
        xs.add(rect.x)
        xs.add(rect.right)
        ys.add(rect.y)
        ys.add(rect.bottom)
    xs = sorted(xs)
    ys = sorted(ys)

    total = 0
    for i in range(len(xs) - 1):
        cell_w = xs[i + 1] - xs[i]
        if cell_w <= 0:
            continue
        cx = (xs[i] + xs[i + 1]) / 2.0
        for j in range(len(ys) - 1):
            cell_h = ys[j + 1] - ys[j]
            if cell_h <= 0:
                continue
            cy = (ys[j] + ys[j + 1]) / 2.0
            if not content_rect.contains(cx, cy):
                continue
            on_screen = any(m.contains(cx, cy) for m in monitor_rects)
            if not on_screen:
                continue
            covered = any(o.contains(cx, cy) for o in occluder_rects)
            if not covered:
                total += cell_w * cell_h
    return total
