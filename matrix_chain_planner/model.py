"""Core data model for the small matrix-chain planner.

The planner works in *scalar elements* as the unit of memory: every matrix
buffer has ``rows * cols`` slots and every kernel workspace is expressed in
the same unit.  Costs are likewise counted in given quantities: multiply-add
operations (``p*q*r`` per multiplication) and copied elements (``rows*cols``
per layout-normalizing copy), combined through :class:`CostWeights`.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Callable, FrozenSet, Mapping, Optional, Tuple, Union


class Layout(str, enum.Enum):
    """Physical major order of a contiguous matrix buffer."""

    ROW_MAJOR = "C"  # row-major / C order: element (i, j) at i*cols + j
    COL_MAJOR = "F"  # column-major / Fortran order: element (i, j) at j*rows + i

    @property
    def other(self) -> "Layout":
        return Layout.COL_MAJOR if self is Layout.ROW_MAJOR else Layout.ROW_MAJOR

    @classmethod
    def parse(cls, value: Union["Layout", str]) -> "Layout":
        if isinstance(value, Layout):
            return value
        text = str(value).strip().lower()
        if text in ("c", "row", "row-major", "row_major", "rows"):
            return cls.ROW_MAJOR
        if text in ("f", "fortran", "col", "column", "col-major", "col_major", "cols"):
            return cls.COL_MAJOR
        raise ValueError(f"unknown layout: {value!r}")


LayoutTriple = Tuple[Layout, Layout, Layout]  # (A layout, B layout, C layout)
WorkspaceFn = Callable[[int, int, int], int]


@dataclass(frozen=True)
class MatrixInput:
    """One occurrence of a matrix in the ordered chain.

    Attributes:
        index: occurrence position (0-based) in chain order.
        rows: logical row count of this occurrence.
        cols: logical column count of this occurrence.
        buffer_id: identity of the underlying storage.  Distinct occurrences
            sharing an id are views of the same buffer (e.g. a transpose
            view); the buffer is counted once and released only after the
            last read of *any* view referencing it.
        allowed_layouts: layouts in which this occurrence is available as a
            contiguous view without a copy.  A kernel requiring another
            layout forces a real layout-conversion copy.
        name: optional human label (defaults to ``A{index}``).
    """

    index: int
    rows: int
    cols: int
    buffer_id: str
    allowed_layouts: FrozenSet[Layout] = field(
        default_factory=lambda: frozenset({Layout.ROW_MAJOR, Layout.COL_MAJOR})
    )
    name: Optional[str] = None

    def __post_init__(self) -> None:
        if self.rows <= 0 or self.cols <= 0:
            raise ValueError(f"matrix {self.name or self.index}: rows/cols must be positive")
        layouts = frozenset(Layout.parse(x) for x in self.allowed_layouts)
        if not layouts:
            raise ValueError(f"matrix {self.name or self.index}: allowed_layouts must be non-empty")
        object.__setattr__(self, "allowed_layouts", layouts)
        if not self.buffer_id:
            raise ValueError("buffer_id must be non-empty")

    @property
    def label(self) -> str:
        return self.name or f"A{self.index}"

    @property
    def elements(self) -> int:
        return self.rows * self.cols


@dataclass(frozen=True)
class KernelSpec:
    """A multiplication kernel.

    Attributes:
        kernel_id: unique identifier.
        supports: finite set of supported ``(layout_A, layout_B, layout_C)``
            triples.  ``layout_C`` is the contiguous output layout.
        workspace: fixed workspace size in elements, or a callable
            ``workspace(rows_a, cols_a, cols_b) -> int`` (the multiplied
            shapes are (p, q) x (q, r)).
        label: optional display name.
    """

    kernel_id: str
    supports: FrozenSet[LayoutTriple]
    workspace: Union[int, WorkspaceFn] = 0
    label: Optional[str] = None

    def __post_init__(self) -> None:
        triples = frozenset(
            (Layout.parse(a), Layout.parse(b), Layout.parse(c))
            for a, b, c in self.supports
        )
        if not triples:
            raise ValueError(f"kernel {self.kernel_id}: supports must be non-empty")
        object.__setattr__(self, "supports", triples)
        if isinstance(self.workspace, int) and self.workspace < 0:
            raise ValueError(f"kernel {self.kernel_id}: workspace must be >= 0")

    @property
    def display(self) -> str:
        return self.label or self.kernel_id

    def workspace_size(self, p: int, q: int, r: int) -> int:
        if callable(self.workspace):
            value = int(self.workspace(p, q, r))
        else:
            value = int(self.workspace)
        if value < 0:
            raise ValueError(f"kernel {self.kernel_id}: negative workspace {value}")
        return value

    def matching_triples(self, la: Optional[Layout] = None, lb: Optional[Layout] = None,
                         lc: Optional[Layout] = None) -> Tuple[LayoutTriple, ...]:
        out = []
        for triple in sorted(self.supports, key=lambda t: tuple(x.value for x in t)):
            a, b, c = triple
            if la is not None and a is not la:
                continue
            if lb is not None and b is not lb:
                continue
            if lc is not None and c is not lc:
                continue
            out.append(triple)
        return tuple(out)


@dataclass(frozen=True)
class CostWeights:
    """Weights turning counted quantities into the given total cost."""

    mac: float = 1.0
    copy: float = 1.0

    def total(self, macs: int, copy_elements: int) -> float:
        return self.mac * macs + self.copy * copy_elements


@dataclass(frozen=True)
class PlanRequest:
    """Everything the planner needs.

    Attributes:
        matrices: chain occurrences in occurrence order.  Adjacent matrices
            must be compatible (``matrices[i].cols == matrices[i + 1].rows``).
        kernels: available multiplication kernels.
        memory_cap: fixed peak-memory cap in elements (``None`` = unlimited).
        weights: cost weights.
        buffer_sizes: optional explicit physical size per ``buffer_id``;
            defaults to the max element footprint of the views sharing it.
        max_candidates: safety bound on enumerated concrete plans
            (``None`` = exhaustive).
    """

    matrices: Tuple[MatrixInput, ...]
    kernels: Tuple[KernelSpec, ...]
    memory_cap: Optional[int] = None
    weights: CostWeights = field(default_factory=CostWeights)
    buffer_sizes: Optional[Mapping[str, int]] = None
    max_candidates: Optional[int] = None

    def __post_init__(self) -> None:
        mats = tuple(self.matrices)
        if len(mats) < 2:
            raise ValueError("a matrix chain needs at least two matrices")
        for i, m in enumerate(mats):
            if m.index != i:
                raise ValueError(
                    f"matrices[{i}] has index={m.index}; the tuple position is "
                    "the occurrence order, so index must equal the position"
                )
        for i in range(len(mats) - 1):
            if mats[i].cols != mats[i + 1].rows:
                raise ValueError(
                    f"incompatible chain at occurrence {i}: "
                    f"{mats[i].label} has cols={mats[i].cols} but "
                    f"{mats[i + 1].label} has rows={mats[i + 1].rows}"
                )
        if not self.kernels:
            raise ValueError("at least one kernel is required")
        kernel_ids = [k.kernel_id for k in self.kernels]
        if len(set(kernel_ids)) != len(kernel_ids):
            raise ValueError(f"duplicate kernel_id values: {kernel_ids}")
        if self.memory_cap is not None and self.memory_cap < 0:
            raise ValueError("memory_cap must be >= 0 or None")
        sizes: dict[str, int] = {}
        for m in mats:
            if m.buffer_id.startswith(("out:", "copy:")):
                raise ValueError(
                    f"buffer_id {m.buffer_id!r} uses a reserved prefix "
                    "('out:' / 'copy:' are generated by the planner)"
                )
            sizes[m.buffer_id] = max(sizes.get(m.buffer_id, 0), m.elements)
        if self.buffer_sizes is not None:
            for bid, size in dict(self.buffer_sizes).items():
                if size < sizes.get(bid, 0):
                    raise ValueError(
                        f"buffer {bid!r} declared size {size} smaller than view "
                        f"footprint {sizes.get(bid)}"
                    )
                sizes[bid] = int(size)
        object.__setattr__(self, "matrices", mats)
        object.__setattr__(self, "kernels", tuple(self.kernels))
        object.__setattr__(self, "_buffer_sizes", dict(sizes))

    @property
    def n(self) -> int:
        return len(self.matrices)

    @property
    def dims(self) -> Tuple[int, ...]:
        """Dimension sequence d_0..d_n with A_i = (d_i, d_{i+1})."""
        return tuple([m.rows for m in self.matrices] + [self.matrices[-1].cols])

    def buffer_size(self, buffer_id: str) -> int:
        return self._buffer_sizes[buffer_id]  # type: ignore[attr-defined]

    def initial_buffers(self) -> "Tuple[InitialBuffer, ...]":
        seen: dict[str, int] = {}
        for m in self.matrices:
            seen.setdefault(m.buffer_id, m.index)
        return tuple(
            InitialBuffer(buffer_id=bid, size=self.buffer_size(bid),
                          first_occurrence=seen[bid])
            for bid in sorted(seen)
        )


@dataclass(frozen=True)
class InitialBuffer:
    buffer_id: str
    size: int
    first_occurrence: int
