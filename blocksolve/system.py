"""Block upper-triangular system model and exact block computation.

A system consists of ``n`` blocks of uniform size ``d``.  The block matrix is
block upper triangular::

    A = [ A_00  A_01  ... A_0n-1 ]
        [   0   A_11  ... A_1n-1 ]
        [  ...                   ]
        [   0    0    ... A_n-1n-1 ]

Each diagonal block ``A_ii`` is invertible.  There are ``q`` right-hand-side
columns, so every block solution ``X_i`` is a ``d x q`` exact rational matrix.

Block ``i`` depends on block ``j`` exactly when the off-diagonal coefficient
block ``A_ij`` contains at least one non-zero integer.  A *zero coefficient
block* (``None`` or an all-zero matrix) therefore never creates a dependency,
whether or not an external sparsity listing mentions it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence, Union

from .errors import (
    ComponentRequestError,
    InvalidSystemError,
    SingularDiagonalError,
)
from .rational import (
    IntMatrix,
    Matrix,
    determinant_exact,
    is_zero_block,
    mat_mul,
    solve_linear,
    to_rational_matrix,
)

RequestItem = Union[int, tuple[int, int, int], "Component"]
Requests = Union[RequestItem, Iterable[RequestItem], None]


@dataclass(frozen=True, order=True)
class Component:
    """One caller-requested scalar component.

    ``block`` is the block index, ``row`` the local row inside the block
    (``0 <= row < block_size``) and ``column`` the right-hand-side column
    (``0 <= column < rhs_columns``).
    """

    block: int
    row: int
    column: int

    def key(self) -> str:
        return f"{self.block}:{self.row}:{self.column}"

    @classmethod
    def parse(cls, value: Any) -> "Component":
        if isinstance(value, Component):
            return value
        if isinstance(value, (tuple, list)) and len(value) == 3:
            return cls(int(value[0]), int(value[1]), int(value[2]))
        raise ComponentRequestError(
            f"cannot interpret request {value!r}; expected a block id (int) "
            "or a (block, row, rhs_column) triple"
        )


@dataclass
class Solution:
    """Exact result of a requested solve.

    ``components`` maps every requested :class:`Component` to its exact
    :class:`Fraction` value.  ``block_values`` holds the full ``d x q``
    rational solution matrix of every block that was solved.
    """

    components: dict[Component, Fraction]
    block_values: dict[int, Matrix]
    requested: tuple[Component, ...]

    def get(self, block: int, row: int = 0, column: int = 0) -> Fraction:
        return self.components[Component(block, row, column)]

    def block(self, block: int) -> Matrix:
        return self.block_values[block]

    def to_dict(self) -> dict[str, str]:
        from .rational import fraction_to_string

        return {c.key(): fraction_to_string(v) for c, v in sorted(self.components.items())}

    def to_floats(self) -> dict[str, float]:
        return {c.key(): float(v) for c, v in sorted(self.components.items())}


class BlockSystem:
    """An immutable-by-convention block upper-triangular integer system."""

    def __init__(
        self,
        block_matrices: Sequence[Sequence[IntMatrix | None]],
        rhs_blocks: Sequence[IntMatrix],
        dependencies: Sequence[Sequence[int]] | None = None,
        *,
        check_triangular: bool = True,
        check_diagonal: bool = True,
    ) -> None:
        self.blocks: list[list[IntMatrix | None]] = [list(row) for row in block_matrices]
        self.n = len(self.blocks)
        if self.n == 0:
            raise InvalidSystemError("block_matrices must contain at least one block")
        for i, row in enumerate(self.blocks):
            if len(row) != self.n:
                raise InvalidSystemError(
                    f"block matrix row {i} has {len(row)} entries, expected {self.n}"
                )

        # Determine and validate the uniform block size from diagonal blocks.
        self.block_size = self._validate_diagonal_shapes()

        # Validate every block cell shape and triangularity.
        for i in range(self.n):
            for j in range(self.n):
                cell = self.blocks[i][j]
                if cell is None:
                    continue
                rows = len(cell)
                width = len(cell[0]) if rows else 0
                if rows != self.block_size or width != self.block_size:
                    raise InvalidSystemError(
                        f"block A[{i}][{j}] is {rows}x{width}, expected "
                        f"{self.block_size}x{self.block_size}"
                    )
                for r in cell:
                    if len(r) != self.block_size:
                        raise InvalidSystemError(f"block A[{i}][{j}] has ragged rows")
                if check_triangular and j < i and not is_zero_block(cell):
                    raise InvalidSystemError(
                        f"system must be block upper triangular but A[{i}][{j}] "
                        f"(below the diagonal) is non-zero"
                    )

        # Right-hand sides: one d x q matrix per block row.
        rhs = list(rhs_blocks)
        if len(rhs) != self.n:
            raise InvalidSystemError(
                f"rhs_blocks has {len(rhs)} entries, expected one per block ({self.n})"
            )
        self.rhs_blocks: list[Matrix] = []
        self.rhs_columns = 0
        for i, mat in enumerate(rhs):
            if len(mat) != self.block_size:
                raise InvalidSystemError(
                    f"rhs block {i} has {len(mat)} rows, expected {self.block_size}"
                )
            q = len(mat[0]) if mat else 0
            for row in mat:
                if len(row) != q:
                    raise InvalidSystemError(f"rhs block {i} has ragged rows")
            if i == 0:
                self.rhs_columns = q
            elif q != self.rhs_columns:
                raise InvalidSystemError(
                    f"rhs block {i} has {q} columns, expected {self.rhs_columns}"
                )
            self.rhs_blocks.append(to_rational_matrix(mat))
        if self.rhs_columns == 0:
            raise InvalidSystemError("at least one right-hand-side column is required")

        # Diagonal invertibility over the rationals (the prompt guarantees it,
        # but we fail fast with a precise error otherwise).
        if check_diagonal:
            for i in range(self.n):
                diag = self.blocks[i][i]
                assert diag is not None
                det = determinant_exact(diag)
                if det == 0:
                    raise SingularDiagonalError(i)

        # Effective block dependencies: declared sparsity (if any) intersected
        # with the blocks that actually contain a non-zero coefficient.  Zero
        # coefficient blocks are always dropped.
        self.declared_dependencies: tuple[tuple[int, ...], ...] | None
        if dependencies is None:
            self.declared_dependencies = None
            candidates: list[range] = [range(self.n) for _ in range(self.n)]
        else:
            declared = [tuple(sorted({int(j) for j in deps})) for deps in dependencies]
            if len(declared) != self.n:
                raise InvalidSystemError(
                    f"dependencies has {len(declared)} lists, expected {self.n}"
                )
            for i, deps in enumerate(declared):
                for j in deps:
                    if not (0 <= j < self.n):
                        raise InvalidSystemError(
                            f"dependencies[{i}] references unknown block {j}"
                        )
                    if j == i:
                        raise InvalidSystemError(
                            f"block {i} cannot list itself as an off-diagonal dependency"
                        )
            self.declared_dependencies = tuple(declared)
            candidates = [declared[i] for i in range(self.n)]

        deps: list[tuple[int, ...]] = []
        for i in range(self.n):
            edges = []
            for j in candidates[i]:
                if j == i:
                    continue
                if is_zero_block(self.blocks[i][j]):
                    # The coefficient term vanishes: no dependency is created.
                    continue
                edges.append(int(j))
            deps.append(tuple(sorted(set(edges))))
        self.deps: tuple[tuple[int, ...], ...] = tuple(deps)

    # ------------------------------------------------------------------ build
    @classmethod
    def from_columns(
        cls,
        block_matrices: Sequence[Sequence[IntMatrix | None]],
        rhs_columns: Sequence[Sequence[int]],
        dependencies: Sequence[Sequence[int]] | None = None,
    ) -> "BlockSystem":
        """Build from flat right-hand-side columns.

        Each ``rhs_columns[c]`` is a flat integer vector of length
        ``n * block_size`` in block-major order (local row ``r`` of block
        ``i`` lives at index ``i * block_size + r``).
        """
        n = len(block_matrices)
        d = _infer_block_size(block_matrices)
        cols = list(rhs_columns)
        if not cols:
            raise InvalidSystemError("at least one rhs column is required")
        total = n * d
        for c, col in enumerate(cols):
            if len(col) != total:
                raise InvalidSystemError(
                    f"rhs column {c} has length {len(col)}, expected {total} (n={n}, d={d})"
                )
        rhs_blocks = [
            [
                [int(cols[c][i * d + r]) for c in range(len(cols))]
                for r in range(d)
            ]
            for i in range(n)
        ]
        return cls(block_matrices, rhs_blocks, dependencies)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BlockSystem":
        """Build from a JSON-friendly mapping (all coefficients are integers).

        Accepted keys:

        * ``blocks`` (required): ``n x n`` list; each cell is ``null`` or a
          ``d x d`` matrix of integers.
        * ``rhs_blocks``: ``n`` matrices of shape ``d x q``; OR
        * ``rhs_columns``: ``q`` flat vectors of length ``n*d``.
        * ``dependencies`` (optional): explicit block-level sparsity lists.
        """
        if "blocks" not in data:
            raise InvalidSystemError("from_dict requires a 'blocks' field")
        blocks = data["blocks"]
        if "rhs_blocks" in data and "rhs_columns" in data:
            raise InvalidSystemError("provide only one of 'rhs_blocks'/'rhs_columns'")
        deps = data.get("dependencies")
        if "rhs_blocks" in data:
            return cls(blocks, data["rhs_blocks"], deps)
        if "rhs_columns" in data:
            return cls.from_columns(blocks, data["rhs_columns"], deps)
        raise InvalidSystemError("from_dict requires 'rhs_blocks' or 'rhs_columns'")

    def to_dict(self, *, include_dependencies: bool = True) -> dict[str, Any]:
        """Serialise to a JSON-friendly mapping (values stay integers)."""
        data: dict[str, Any] = {
            "blocks": [
                [None if cell is None else [list(row) for row in cell] for cell in row]
                for row in self.blocks
            ],
            "rhs_blocks": [
                [[int(v.numerator) if v.denominator == 1 else v for v in row] for row in rb]
                for rb in self.rhs_blocks
            ],
        }
        if include_dependencies:
            data["dependencies"] = [list(d) for d in self.deps]
        return data

    # ------------------------------------------------------------- validation
    def _validate_diagonal_shapes(self) -> int:
        sizes: set[int] = set()
        for i in range(self.n):
            diag = self.blocks[i][i]
            if diag is None:
                raise InvalidSystemError(f"diagonal block A[{i}][{i}] is missing")
            if len(diag) == 0 or any(len(row) == 0 for row in diag):
                raise InvalidSystemError(f"diagonal block A[{i}][{i}] is empty")
            d = len(diag)
            width = len(diag[0])
            if d != width or any(len(row) != d for row in diag):
                raise InvalidSystemError(
                    f"diagonal block A[{i}][{i}] must be square, got {d}x{width}"
                )
            sizes.add(d)
        if len(sizes) != 1:
            raise InvalidSystemError(
                f"all diagonal blocks must share one size, got sizes {sorted(sizes)}"
            )
        return next(iter(sizes))

    # -------------------------------------------------------------- requests
    def parse_requests(self, requests: Requests) -> tuple[Component, ...]:
        """Normalise caller requests into a sorted tuple of :class:`Component`."""
        if requests is None:
            return tuple(
                sorted(
                    Component(b, r, c)
                    for b in range(self.n)
                    for r in range(self.block_size)
                    for c in range(self.rhs_columns)
                )
            )

        items: list[RequestItem]
        if isinstance(requests, int):
            items = [requests]
        elif isinstance(requests, Component):
            items = [requests]
        elif (
            isinstance(requests, tuple)
            and len(requests) == 3
            and all(isinstance(x, int) and not isinstance(x, bool) for x in requests)
        ):
            # A bare (block, local_row, rhs_column) triple is one component.
            items = [requests]  # type: ignore[list-item]
        else:
            try:
                items = list(requests)  # type: ignore[arg-type]
            except TypeError as exc:  # pragma: no cover - defensive
                raise ComponentRequestError(f"cannot interpret requests {requests!r}") from exc

        components: set[Component] = set()
        for item in items:
            if isinstance(item, int):
                b = item
                if not (0 <= b < self.n):
                    raise ComponentRequestError(f"requested block {b} out of range [0,{self.n})")
                for r in range(self.block_size):
                    for c in range(self.rhs_columns):
                        components.add(Component(b, r, c))
            else:
                comp = Component.parse(item)
                if not (0 <= comp.block < self.n):
                    raise ComponentRequestError(
                        f"requested block {comp.block} out of range [0,{self.n})"
                    )
                if not (0 <= comp.row < self.block_size):
                    raise ComponentRequestError(
                        f"requested local row {comp.row} outside block {comp.block} "
                        f"(size {self.block_size})"
                    )
                if not (0 <= comp.column < self.rhs_columns):
                    raise ComponentRequestError(
                        f"requested rhs column {comp.column} outside "
                        f"[0,{self.rhs_columns})"
                    )
                components.add(comp)
        return tuple(sorted(components))

    def required_blocks(self, requests: Requests) -> tuple[int, ...]:
        return tuple(sorted({c.block for c in self.parse_requests(requests)}))

    def closure(self, required_blocks: Sequence[int]) -> tuple[int, ...]:
        """Transitive dependency closure of ``required_blocks`` (sorted)."""
        seen: set[int] = set()
        stack = list(required_blocks)
        while stack:
            i = stack.pop()
            if i in seen:
                continue
            seen.add(i)
            stack.extend(self.deps[i])
        return tuple(sorted(seen))

    def topological_order(self, blocks: Sequence[int]) -> list[int]:
        """Return blocks in an order where every dependency precedes its user.

        For the upper-triangular layout this is descending block index, but a
        Kahn sort over the effective edges makes the guarantee explicit.
        """
        wanted = set(blocks)
        # Edge i -> j means "i depends on j"; so j must be solved before i.
        indeg = {i: 0 for i in wanted}
        for i in wanted:
            for j in self.deps[i]:
                if j in wanted:
                    indeg[i] += 1
        # Nodes with no unresolved dependencies first? We need dependencies
        # (targets j) before dependents (sources i). Build reverse orientation:
        # process nodes whose deps are done.
        done: set[int] = set()
        order: list[int] = []
        remaining = set(wanted)
        while remaining:
            ready = sorted(
                (i for i in remaining if all(j in done for j in self.deps[i] if j in wanted)),
                reverse=True,
            )
            if not ready:
                raise InvalidSystemError("dependency graph contains a cycle; cannot solve")
            for i in ready:
                order.append(i)
                done.add(i)
                remaining.discard(i)
        return order

    # --------------------------------------------------------------- compute
    def compute_block(
        self,
        block: int,
        slot_values: Mapping[int, Matrix],
    ) -> Matrix:
        """Solve one block using the dependency results currently in slots.

        ``slot_values`` maps each resident block id to its exact ``d x q``
        solution matrix.  Every effective dependency of ``block`` must be
        present; otherwise :class:`KeyError` (wrapped by the executor into a
        :class:`PlanExecutionError`) is raised.
        """
        if not (0 <= block < self.n):
            raise InvalidSystemError(f"block {block} out of range")
        rhs = [row[:] for row in self.rhs_blocks[block]]  # d x q Fractions
        for j in self.deps[block]:
            if j not in slot_values:
                raise KeyError(f"dependency block {j} of block {block} is not in a slot")
            coefficient = self.blocks[block][j]
            assert coefficient is not None
            contribution = mat_mul(coefficient, slot_values[j])
            for r in range(self.block_size):
                for c in range(self.rhs_columns):
                    rhs[r][c] -= contribution[r][c]
        diag = self.blocks[block][block]
        assert diag is not None
        return solve_linear(diag, rhs)

    def solve_requested(self, requests: Requests = None) -> Solution:
        """Solve the system (exact rationals) and return requested components.

        Only the transitive dependency closure of the requested components is
        solved; blocks outside it are untouched.  This is the baseline
        one-execution-per-block solve with unlimited storage.
        """
        requested = self.parse_requests(requests)
        needed = self.closure({c.block for c in requested})
        order = self.topological_order(needed)
        values: dict[int, Matrix] = {}
        for i in order:
            values[i] = self.compute_block(i, values)
        components = {c: values[c.block][c.row][c.column] for c in requested}
        return Solution(components=components, block_values=values, requested=requested)

    def solve_all(self) -> Solution:
        """Solve every block and return all ``n*d*q`` components."""
        return self.solve_requested(None)

    # ------------------------------------------------------------- introspect
    def minimum_slots_needed(self, requests: Requests = None) -> int:
        """Smallest slot count that can ever execute the required closure.

        Executing block ``i`` needs all ``len(deps[i])`` dependency results
        simultaneously plus one free slot for ``X_i`` itself, so the bound is
        ``1 + max_i |deps[i]|`` over the closure (at least 1).
        """
        blocks = self.required_blocks(requests) if requests is not None else range(self.n)
        closure = self.closure(blocks)
        return max((len(self.deps[i]) for i in closure), default=0) + 1


def _infer_block_size(block_matrices: Sequence[Sequence[IntMatrix | None]]) -> int:
    for row in block_matrices:
        for cell in row:
            if cell is not None and len(cell) > 0:
                return len(cell)
    raise InvalidSystemError("cannot infer block size: all blocks are empty/None")
