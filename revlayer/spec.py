"""Declarative specification of a paired-integer reversible layer.

A layer transforms an activation pair ``(left, right)`` of integer vectors
in the order fixed by the runtime (layer list order, and component index
order for the cached digits)::

    added[i] = left[i] + sum_j W[i][j] * right[j] + b[i]
    for each divided component i (sorted index order):
        q[i], r[i] = floor_div(added[i], d_i)   # Python // and %
        transformed[i] = q[i]
    other components: transformed[i] = added[i]
    output = (right, transformed)                 # swap the two halves

The remainder digits ``r_i`` are exactly the information that must be
cached to undo the floor division; the affine addition and the swap are
exactly invertible from the activation pair itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .errors import SpecError

__all__ = ["DivisionSpec", "LayerSpec", "coerce_divisions", "Pair"]

Pair = tuple[tuple[int, ...], tuple[int, ...]]


def _as_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SpecError(f"{what} must be an integer, got {type(value).__name__}")
    return value


@dataclass(frozen=True)
class DivisionSpec:
    """Floor-division settings for the specified left-half components.

    ``indices`` and ``divisors`` are aligned; indices are unique and sorted.
    """

    indices: tuple[int, ...]
    divisors: tuple[int, ...]

    def __post_init__(self) -> None:
        indices = tuple(_as_int(i, "division index") for i in self.indices)
        divisors = tuple(_as_int(d, "divisor") for d in self.divisors)
        if len(indices) != len(divisors):
            raise SpecError("DivisionSpec indices and divisors must have equal length")
        if len(set(indices)) != len(indices):
            raise SpecError(f"division indices must be unique, got {indices!r}")
        if list(indices) != sorted(indices):
            raise SpecError(f"division indices must be sorted, got {indices!r}")
        for i, d in zip(indices, divisors):
            if i < 0:
                raise SpecError(f"division index must be non-negative, got {i}")
            if d < 1:
                raise SpecError(f"divisor must be a positive integer, got {d} for index {i}")
        # Frozen dataclass: normalise via object.__setattr__ if inputs were lists.
        object.__setattr__(self, "indices", indices)
        object.__setattr__(self, "divisors", divisors)

    @classmethod
    def uniform(cls, indices: Sequence[int], divisor: int) -> "DivisionSpec":
        """All listed components are divided by the same positive divisor."""
        idx = tuple(sorted(_as_int(i, "division index") for i in indices))
        d = _as_int(divisor, "divisor")
        return cls(idx, (d,) * len(idx))

    @classmethod
    def from_mapping(cls, divisions: Mapping[int, int] | Sequence[tuple[int, int]]) -> "DivisionSpec":
        """Build from ``{index: divisor}`` or a sequence of ``(index, divisor)``."""
        if isinstance(divisions, Mapping):
            items = list(divisions.items())
        else:
            items = list(divisions)
        pairs = [(_as_int(i, "division index"), _as_int(d, "divisor")) for i, d in items]
        pairs.sort(key=lambda p: p[0])
        return cls(tuple(i for i, _ in pairs), tuple(d for _, d in pairs))

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return bool(self.indices)


def coerce_divisions(
    divisions: "DivisionSpec | Mapping[int, int] | Sequence[tuple[int, int]] | None",
) -> DivisionSpec | None:
    """Normalise the various accepted division declarations."""
    if divisions is None:
        return None
    if isinstance(divisions, DivisionSpec):
        return divisions
    if isinstance(divisions, Mapping):
        return DivisionSpec.from_mapping(divisions)
    if isinstance(divisions, Sequence) and not isinstance(divisions, (str, bytes)):
        # A bare sequence of pairs; a sequence of ints is ambiguous and rejected.
        if divisions and not isinstance(divisions[0], (tuple, list)):
            raise SpecError(
                "divisions sequence must contain (index, divisor) pairs, e.g. [(1, 3), (3, 5)]"
            )
        return DivisionSpec.from_mapping(divisions)
    raise SpecError(f"unsupported divisions declaration: {divisions!r}")


@dataclass(frozen=True)
class LayerSpec:
    """Immutable description of one reversible layer.

    Parameters
    ----------
    name:
        Human-readable layer name (used in reports).
    weight:
        Integer affine matrix ``W`` with shape ``(left_dim, right_dim)``.
    bias:
        Integer bias vector ``b`` of length ``left_dim``.
    divisions:
        Optional component divisions.  Accepts a :class:`DivisionSpec`, a
        ``{index: divisor}`` mapping, or ``[(index, divisor), ...]``.
        Use :meth:`DivisionSpec.uniform` for one divisor over many indices.
    """

    name: str
    weight: tuple[tuple[int, ...], ...]
    bias: tuple[int, ...]
    divisions: DivisionSpec | None = field(default=None)

    def __init__(
        self,
        name: str,
        weight: Sequence[Sequence[int]],
        bias: Sequence[int],
        divisions: "DivisionSpec | Mapping[int, int] | Sequence[tuple[int, int]] | None" = None,
    ) -> None:
        if not isinstance(name, str) or not name:
            raise SpecError("layer name must be a non-empty string")
        rows = tuple(
            tuple(_as_int(v, f"weight[{r}][{c}]") for c, v in enumerate(row))
            for r, row in enumerate(weight)
        )
        bias_t = tuple(_as_int(v, f"bias[{i}]") for i, v in enumerate(bias))
        if not rows:
            raise SpecError("weight must have at least one row (left half is non-empty)")
        right_dim = len(rows[0])
        if right_dim == 0:
            raise SpecError("weight rows must be non-empty (right half is non-empty)")
        for r, row in enumerate(rows):
            if len(row) != right_dim:
                raise SpecError(
                    f"weight row {r} has length {len(row)}, expected right_dim={right_dim}"
                )
        left_dim = len(rows)
        if len(bias_t) != left_dim:
            raise SpecError(
                f"bias length {len(bias_t)} != weight rows (left_dim) {left_dim}"
            )
        div = coerce_divisions(divisions)
        if div is not None:
            for i in div.indices:
                if i >= left_dim:
                    raise SpecError(
                        f"division index {i} out of range for left_dim={left_dim}"
                    )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "weight", rows)
        object.__setattr__(self, "bias", bias_t)
        object.__setattr__(self, "divisions", div)

    @property
    def left_dim(self) -> int:
        return len(self.weight)

    @property
    def right_dim(self) -> int:
        return len(self.weight[0])

    @property
    def divided_indices(self) -> tuple[int, ...]:
        return self.divisions.indices if self.divisions is not None else ()

    @property
    def divisors(self) -> tuple[int, ...]:
        return self.divisions.divisors if self.divisions is not None else ()

    def affine_component(self, i: int, right: Sequence[int]) -> int:
        """Compute ``W[i] @ right + b[i]`` with exact integer arithmetic."""
        row = self.weight[i]
        total = self.bias[i]
        for w, r in zip(row, right):
            total += w * r
        return total
