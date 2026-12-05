"""Input operators and their known possible refinement branches.

An :class:`InputSpec` describes one input operator:

* ``initial`` is the rational closed interval published at layer 0 (known
  without reading);
* ``branches`` are the known possible outcomes of reading the next layer.
  Each :class:`LayerBranch` carries the narrower interval it reveals, the
  cost of that read outcome, and optional ``children`` describing the next
  layer's conditional branches after this branch is revealed.

Depth in the tree is the layer number; siblings are the alternative branches
at one layer.  The actual branch is revealed only at read time by a
:class:`~expr_eval.revealers.Revealer` injected into the evaluator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence, Tuple

from .intervals import Interval, to_fraction


@dataclass(frozen=True)
class LayerBranch:
    """One possible refinement outcome at the next layer."""

    interval: Any
    cost: Any = 0
    children: Tuple["LayerBranch", ...] = ()

    def __post_init__(self) -> None:
        interval = Interval.coerce(self.interval)
        object.__setattr__(self, "interval", interval)
        object.__setattr__(self, "cost", to_fraction(self.cost))
        children = tuple(coerce_branch(child) for child in self.children)
        object.__setattr__(self, "children", children)

    @property
    def is_leaf(self) -> bool:
        return not self.children


def coerce_branch(value: Any) -> LayerBranch:
    """Coerce a ``LayerBranch`` or compact tuple/mapping into a branch.

    Accepted compact forms:

    * ``LayerBranch(...)``
    * ``(lo, hi)``
    * ``(lo, hi, cost)``
    * ``(lo, hi, cost, children)`` where ``children`` is a sequence of branches
    * a mapping with keys ``interval`` (or ``lo``/``hi``), ``cost`` and
      ``children`` (or ``next``)
    """
    if isinstance(value, LayerBranch):
        return value
    if isinstance(value, Mapping):
        if "interval" in value:
            interval = value["interval"]
        else:
            interval = (value["lo"], value["hi"])
        cost = value.get("cost", 0)
        children = value.get("children", value.get("next", ()))
        return LayerBranch(interval=interval, cost=cost, children=tuple(children))
    if isinstance(value, (tuple, list)):
        if len(value) == 2:
            interval, cost, children = value, 0, ()
        elif len(value) == 3:
            interval, cost, children = (value[0], value[1]), value[2], ()
        elif len(value) == 4:
            interval, cost, children = (value[0], value[1]), value[2], value[3]
        else:
            raise ValueError(f"cannot interpret branch tuple {value!r}")
        return LayerBranch(interval=interval, cost=cost, children=tuple(children))
    raise TypeError(f"cannot coerce {type(value).__name__!r} to LayerBranch")


@dataclass(frozen=True)
class InputSpec:
    """Specification of one named input operator."""

    id: str
    initial: Any
    branches: Tuple[LayerBranch, ...] = ()

    def __post_init__(self) -> None:
        initial = Interval.coerce(self.initial)
        object.__setattr__(self, "initial", initial)
        branches = tuple(coerce_branch(branch) for branch in self.branches)
        object.__setattr__(self, "branches", branches)

    def validate_nesting(self) -> None:
        """Check the platform invariant: every branch is strictly narrower.

        Each child interval must be a closed sub-interval of its parent and
        must differ from it (the layer really narrows the uncertainty).
        """
        _check_level(self.id, self.initial, self.branches, path=())


def _check_level(
    input_id: str,
    parent: Interval,
    branches: Sequence[LayerBranch],
    path: Tuple[int, ...],
) -> None:
    for index, branch in enumerate(branches):
        where = f"input {input_id!r} path={path + (index,)}"
        child = branch.interval
        if not (child.lo >= parent.lo and child.hi <= parent.hi):
            raise ValueError(
                f"refinement branch at {where} interval {child} is not contained "
                f"in parent interval {parent}"
            )
        if child == parent:
            raise ValueError(
                f"refinement branch at {where} has the same interval {child} as "
                f"its parent; layers must become strictly narrower"
            )
        _check_level(input_id, child, branch.children, path + (index,))


def branches_at(spec: InputSpec, path: Sequence[int]) -> Tuple[LayerBranch, ...]:
    """Return the alternative branches available after following ``path``.

    An empty path means the first read of the input (children of ``initial``).
    """
    level: Tuple[LayerBranch, ...] = spec.branches
    for index in path:
        try:
            node = level[index]
        except IndexError as exc:
            raise IndexError(
                f"branch index {index} out of range at path {tuple(path)} "
                f"for input {spec.id!r}"
            ) from exc
        level = node.children
    return level


def interval_at(spec: InputSpec, path: Sequence[int]) -> Interval:
    """Return the current interval after following ``path`` (empty -> initial)."""
    if not path:
        return spec.initial
    node = spec.branches[path[0]]
    for index in path[1:]:
        node = node.children[index]
    return node.interval
