"""Adapter and layer data model.

An adapter is two low-rank factors plus the rational coefficient its layer
applies.  ``transpose`` selects how the pair forms the weight difference:

    "none" / "plain"      D_adapter = coefficient * (A @ B)
    "T" / "transpose"     D_adapter = coefficient * (A.T @ B.T)

In the plain case the trained pair is ``A`` (``d x r``) and ``B`` (``r x n``).
Under the transposed convention the factors are stored in the *transposed*
layout the trainer emitted, so ``A`` is ``r x d`` and ``B`` is ``n x r`` and
the product ``A.T @ B.T`` is again ``d x n``.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Tuple

from .linalg import (
        Matrix,
        add,
        matrix,
        multiply,
        rank,
        scale,
        shape,
        transpose,
        zeros,
)
from .rational import NumberLike, to_fraction


_TRANSPOSE_ALIASES = {
        "none": "none",
        "plain": "none",
        "asis": "none",
        "as-is": "none",
        "": "none",
        "t": "T",
        "transpose": "T",
        "transposed": "T",
        "swap": "T",
}


def normalize_transpose(convention: str) -> str:
    key = str(convention).strip().lower()
    if key not in _TRANSPOSE_ALIASES:
        raise ValueError(
                f"unknown transpose convention {convention!r}; use 'none' or 'T'"
        )
    return _TRANSPOSE_ALIASES[key]


@dataclass(frozen=True)
class Adapter:
    """One trained adapter: factors ``a``/``b``, coefficient and convention."""

    a: Tuple[Tuple[Fraction, ...], ...]
    b: Tuple[Tuple[Fraction, ...], ...]
    coefficient: Fraction
    transpose: str = "none"
    label: str = ""

    def __init__(
            self,
            a: Iterable[Iterable[NumberLike]],
            b: Iterable[Iterable[NumberLike]],
            coefficient: NumberLike = 1,
            transpose: str = "none",
            label: str = "",
    ) -> None:
        a_mat = matrix(a)
        b_mat = matrix(b)
        if not a_mat or not b_mat:
            raise ValueError("adapter factors must be non-empty")
        convention = normalize_transpose(transpose)
        inner_left = len(a_mat[0]) if convention == "none" else len(a_mat)
        inner_right = len(b_mat) if convention == "none" else len(b_mat[0])
        if inner_left != inner_right:
            raise ValueError(
                    f"adapter {str(label)!r}: factor inner dimensions disagree "
                    f"({inner_left} vs {inner_right}) under transpose "
                    f"convention {convention!r}"
            )
        object.__setattr__(self, "a", tuple(tuple(v) for v in a_mat))
        object.__setattr__(self, "b", tuple(tuple(v) for v in b_mat))
        object.__setattr__(self, "coefficient", to_fraction(coefficient))
        object.__setattr__(self, "transpose", convention)
        object.__setattr__(self, "label", str(label))

    # -- factor views ------------------------------------------------------
    def applied_factors(self) -> Tuple[Matrix, Matrix]:
        """The pair actually multiplied to form the contribution."""
        a = [list(row) for row in self.a]
        b = [list(row) for row in self.b]
        if self.transpose == "T":
            a = transpose(a)
            b = transpose(b)
        return a, b

    def contribution_shape(self) -> Tuple[int, int]:
        a, b = self.applied_factors()
        if shape(a)[1] != shape(b)[0]:
            raise ValueError(
                    f"adapter {self.label!r}: inner dimensions disagree "
                    f"({shape(a)[1]} vs {shape(b)[0]}) after transpose "
                    f"convention {self.transpose!r}"
            )
        return (shape(a)[0], shape(b)[1])

    def difference(self) -> Matrix:
        """Materialise ``coefficient * (A @ B)`` exactly (``d x n``)."""
        a, b = self.applied_factors()
        if shape(a)[1] != shape(b)[0]:
            raise ValueError(
                    f"adapter {self.label!r}: inner dimensions disagree "
                    f"({shape(a)[1]} vs {shape(b)[0]}) after transpose "
                    f"convention {self.transpose!r}"
            )
        product = multiply(a, b)
        if self.coefficient == 1:
            return product
        return scale(product, self.coefficient)

    def factor_rank(self) -> int:
        a, b = self.applied_factors()
        return min(shape(a)[0], shape(a)[1], shape(b)[1])

    def apply_to(self, inputs: Matrix) -> Matrix:
        """``coefficient * A @ (B @ X)`` for input feature rows ``X`` (``n x m``).

        Only used for verification against direct per-adapter stacking; the
        deployed path goes through the shared base instead.
        """
        a, b = self.applied_factors()
        if shape(inputs)[0] != shape(b)[1]:
            raise ValueError(
                    f"adapter {self.label!r}: input has {shape(inputs)[0]} rows, "
                    f"expected {shape(b)[1]}"
            )
        out = multiply(a, multiply(b, inputs))
        if self.coefficient != 1:
            return scale(out, self.coefficient)
        return out


@dataclass(frozen=True)
class LayerSpec:
    """A deployment layer whose weight difference is the sum of adapters.

    ``slot_budget`` is an optional per-layer cap on shared base columns; when
    several layers share a group and no explicit group budget is given, the
    effective budget is the smallest declared per-layer budget.
    """

    name: str
    adapters: Tuple[Adapter, ...]
    slot_budget: int | None = None

    def __init__(
            self,
            name: str,
            adapters: Iterable[Adapter],
            slot_budget: int | None = None,
    ) -> None:
        adapters_tuple = tuple(adapters)
        if not adapters_tuple:
            raise ValueError(f"layer {name!r} has no adapters")
        for adapter in adapters_tuple:
            if not isinstance(adapter, Adapter):
                raise TypeError(f"layer {name!r} got a non-Adapter contribution")
        if slot_budget is not None:
            if isinstance(slot_budget, bool) or not isinstance(slot_budget, int):
                raise TypeError("slot_budget must be a non-negative integer or None")
            if slot_budget < 0:
                raise ValueError("slot_budget must be non-negative")
        object.__setattr__(self, "name", str(name))
        object.__setattr__(self, "adapters", adapters_tuple)
        object.__setattr__(self, "slot_budget", slot_budget)

    @property
    def width(self) -> int:
        return self._checked_shape()[0]

    @property
    def input_dim(self) -> int:
        return self._checked_shape()[1]

    def _checked_shape(self) -> Tuple[int, int]:
        shapes = {adapter.contribution_shape() for adapter in self.adapters}
        if len(shapes) != 1:
            raise ValueError(
                    f"adapters in layer {self.name!r} disagree on contribution "
                    f"shape: {sorted(shapes)}"
            )
        return shapes.pop()

    def target_difference(self) -> Matrix:
        """Exact summed weight difference of all adapters in this layer."""
        width, input_dim = self._checked_shape()
        total = zeros(width, input_dim)
        for adapter in self.adapters:
            total = add(total, adapter.difference())
        return total

    def target_rank(self) -> int:
        return rank(self.target_difference())

    def stacked_difference(self, inputs: Matrix) -> Matrix:
        """Sum each adapter's own output on ``inputs`` (the reference behaviour)."""
        width, input_dim = self._checked_shape()
        if shape(inputs)[0] != input_dim:
            raise ValueError(
                    f"layer {self.name!r}: input has {shape(inputs)[0]} rows, "
                    f"expected {input_dim}"
            )
        total = zeros(width, shape(inputs)[1])
        for adapter in self.adapters:
            total = add(total, adapter.apply_to(inputs))
        return total
