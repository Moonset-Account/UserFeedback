"""Core domain objects for the whiteboard replay exporter.

The library is intentionally stdlib-only.  Coordinates are discrete grid cells
``(x, y)`` with ``x`` increasing to the right and ``y`` increasing downward.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence, Union

Cell = tuple[int, int]


def as_cell(value: Sequence[int]) -> Cell:
    """Convert a two-item coordinate sequence to a validated ``(x, y)``."""
    if len(value) != 2:
        raise ValueError(f"a cell must contain exactly x and y, got {value!r}")
    x, y = value
    if not isinstance(x, int) or not isinstance(y, int) or isinstance(x, bool) or isinstance(y, bool):
        raise TypeError(f"cell coordinates must be integers, got {value!r}")
    return x, y


def as_cells(values: Sequence[Sequence[int]]) -> tuple[Cell, ...]:
    return tuple(as_cell(cell) for cell in values)


@dataclass(frozen=True)
class GridSpec:
    """Dimensions of the small dot matrix."""

    width: int
    height: int

    def __post_init__(self) -> None:
        if isinstance(self.width, bool) or isinstance(self.height, bool):
            raise TypeError("grid dimensions must be integers")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("grid width and height must be positive")

    def contains(self, cell: Cell) -> bool:
        x, y = cell
        return 0 <= x < self.width and 0 <= y < self.height

    def validate_cell(self, cell: Cell) -> None:
        if not self.contains(cell):
            raise ValueError(f"cell {cell} is outside grid {self.width}x{self.height}")

    def validate_cells(self, cells: Sequence[Cell]) -> None:
        for cell in cells:
            self.validate_cell(cell)


@dataclass(frozen=True)
class Stroke:
    """An authored brush stroke and its source identity.

    ``stroke_id`` is the immutable source identifier used by eraser hit
    resolution.  Export renumbering happens only after permission filtering.
    """

    stroke_id: str
    author: str
    cells: tuple[Cell, ...]
    color: str = "#000000"

    def __post_init__(self) -> None:
        if not isinstance(self.stroke_id, str) or not self.stroke_id:
            raise ValueError("stroke_id must be a non-empty string")
        if not isinstance(self.author, str) or not self.author:
            raise ValueError("stroke author must be a non-empty string")
        cells = as_cells(self.cells)
        if not cells:
            raise ValueError(f"stroke {self.stroke_id!r} has no cells")
        object.__setattr__(self, "cells", cells)


@dataclass(frozen=True)
class BrushOperation:
    """A brush operation that creates one stroke."""

    operation_id: str
    stroke: Stroke

    @property
    def author(self) -> str:
        return self.stroke.author


@dataclass(frozen=True)
class EraseOperation:
    """An eraser footprint expressed as the grid cells touched by the eraser."""

    operation_id: str
    author: str
    cells: tuple[Cell, ...]

    def __post_init__(self) -> None:
        if not self.operation_id:
            raise ValueError("erase operation_id must be non-empty")
        if not self.author:
            raise ValueError("erase author must be non-empty")
        cells = as_cells(self.cells)
        if not cells:
            raise ValueError(f"erase {self.operation_id!r} has no cells")
        object.__setattr__(self, "cells", cells)


Operation = Union[BrushOperation, EraseOperation]


@dataclass(frozen=True)
class VersionNode:
    """One published stopping point in the version tree.

    The root has ``parent_id is None`` and no operation.  Every other node is
    the result of applying ``operation`` to its parent version.  A branch made
    after undo is therefore represented by pointing a new node at an older
    parent; undo itself is navigation between tree nodes, not a mutation.
    """

    version_id: str
    parent_id: str | None
    operation: Operation | None = None

    def __post_init__(self) -> None:
        if not self.version_id:
            raise ValueError("version_id must be non-empty")
        if self.parent_id is not None and not self.parent_id:
            raise ValueError("parent_id may be None or non-empty")
        if (self.parent_id is None) != (self.operation is None):
            raise ValueError("only the root version may have no parent and no operation")


@dataclass(frozen=True)
class VersionTree:
    """A validated version tree with a small grid."""

    grid: GridSpec
    nodes: tuple[VersionNode, ...]
    root_id: str = "v0"

    def __post_init__(self) -> None:
        if not self.nodes:
            raise ValueError("version tree must contain at least a root")
        ids = [node.version_id for node in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError("version ids must be unique")
        by_id = {node.version_id: node for node in self.nodes}
        if self.root_id not in by_id:
            raise ValueError(f"root {self.root_id!r} is not in nodes")
        root = by_id[self.root_id]
        if root.parent_id is not None or root.operation is not None:
            raise ValueError("the designated root must have no parent or operation")

        for node in self.nodes:
            if node.version_id == self.root_id:
                continue
            if node.parent_id is None:
                raise ValueError(f"node {node.version_id!r} is an additional root")
            if node.parent_id not in by_id:
                raise ValueError(
                    f"node {node.version_id!r} references missing parent {node.parent_id!r}"
                )
            if node.operation is None:
                raise ValueError(f"non-root node {node.version_id!r} has no operation")
            if isinstance(node.operation, BrushOperation):
                self.grid.validate_cells(node.operation.stroke.cells)
            else:
                self.grid.validate_cells(node.operation.cells)

        # Parent chains must terminate at the designated root (no cycles).
        for node in self.nodes:
            seen: set[str] = set()
            current = node
            while current.version_id != self.root_id:
                if current.version_id in seen:
                    raise ValueError(f"version tree contains a cycle at {current.version_id!r}")
                seen.add(current.version_id)
                parent_id = current.parent_id
                assert parent_id is not None
                current = by_id[parent_id]
            if current.version_id != self.root_id:  # pragma: no cover - guarded above
                raise ValueError("parent chain does not reach root")

    def node_map(self) -> dict[str, VersionNode]:
        return {node.version_id: node for node in self.nodes}

    def children_map(self) -> dict[str, tuple[VersionNode, ...]]:
        result: dict[str, list[VersionNode]] = {}
        for node in self.nodes:
            if node.parent_id is not None:
                result.setdefault(node.parent_id, []).append(node)
        return {parent: tuple(children) for parent, children in result.items()}

    def path_to(self, version_id: str) -> tuple[str, ...]:
        """Return root-to-``version_id`` ids, including both endpoints."""
        by_id = self.node_map()
        path: list[str] = []
        current = by_id[version_id]
        while True:
            path.append(current.version_id)
            if current.version_id == self.root_id:
                break
            assert current.parent_id is not None
            current = by_id[current.parent_id]
        return tuple(reversed(path))

    def all_paths(self) -> tuple[tuple[str, ...], ...]:
        """Root-to-every-node paths; every version is a possible stop."""
        return tuple(self.path_to(node.version_id) for node in self.nodes)

    def leaf_paths(self) -> tuple[tuple[str, ...], ...]:
        children = self.children_map()
        return tuple(
            self.path_to(node.version_id)
            for node in self.nodes
            if node.version_id not in children
        )


@dataclass(frozen=True)
class PublicationPolicy:
    """Source-stroke permission policy.

    A revoked id is bound to the original stroke source.  Revocation is global
    for the exported publication: the stroke's coordinates never enter the
    export expression.
    """

    revoked_stroke_ids: frozenset[str] = frozenset()

    @classmethod
    def revoke(cls, *stroke_ids: str) -> "PublicationPolicy":
        return cls(frozenset(stroke_ids))

    def is_allowed(self, stroke_id: str) -> bool:
        return stroke_id not in self.revoked_stroke_ids

    def allowed(self, stroke_ids: Sequence[str]) -> tuple[str, ...]:
        return tuple(sid for sid in stroke_ids if self.is_allowed(sid))


@dataclass(frozen=True)
class Pixel:
    """One visible dot and the source stroke that currently owns it."""

    color: str
    author: str
    stroke_id: str


@dataclass(frozen=True)
class DotMatrix:
    """A small raster synthesized from a set of active stroke layers."""

    grid: GridSpec
    pixels: Mapping[Cell, Pixel] = field(default_factory=dict)

    def visual_key(self) -> tuple[tuple[int, int, str], ...]:
        """Coordinate/color signature used for picture equality checks."""
        return tuple(
            (x, y, self.pixels[(x, y)].color)
            for y in range(self.grid.height)
            for x in range(self.grid.width)
            if (x, y) in self.pixels
        )

    def occupied_cells(self) -> tuple[Cell, ...]:
        return tuple(sorted(self.pixels))

    def render(self, missing: str = ".", dot: str = "#") -> str:
        rows: list[str] = []
        for y in range(self.grid.height):
            row = []
            for x in range(self.grid.width):
                pixel = self.pixels.get((x, y))
                row.append(missing if pixel is None else dot)
            rows.append("".join(row))
        return "\n".join(rows)


def matrix_from_pixels(grid: GridSpec, pixels: Mapping[Cell, Pixel]) -> DotMatrix:
    return DotMatrix(grid=grid, pixels=dict(sorted(pixels.items())))
