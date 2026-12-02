"""Offline packing core.

Given trained adapters grouped into layers, and a declaration that some layers
share one adapter base, compute the smallest common column space that spans
every layer's summed weight difference, encode the shared base plus each
layer's narrow fractional coefficients, and lay the result out in server load
order.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Sequence, Tuple

from .linalg import (
        ColumnBasis,
        IndependentDirections,
        InsufficientSlots,
        Matrix,
        PackingError,
        UnfitColumn,
        linear_combination,
        rank,
        select_independent_columns,
        shape,
        solve_in_span,
        vectors_as_columns,
)
from .model import LayerSpec


@dataclass(frozen=True)
class SharedGroup:
    """Declares that named layers share one adapter base.

    ``slots`` caps how many base columns the group may use across all its
    layers; ``None`` means "use the exact minimal dimension".
    """

    name: str
    layers: Tuple[str, ...]
    slots: int | None = None

    def __init__(self, name: str, layers: Sequence[str], slots: int | None = None) -> None:
        names = tuple(str(layer) for layer in layers)
        if not names:
            raise ValueError(f"group {name!r} has no layers")
        if len(set(names)) != len(names):
            raise ValueError(f"group {name!r} names a layer more than once")
        if slots is not None:
            if isinstance(slots, bool) or not isinstance(slots, int):
                raise TypeError("slots must be a non-negative integer or None")
            if slots < 0:
                raise ValueError("slots must be non-negative")
        object.__setattr__(self, "name", str(name))
        object.__setattr__(self, "layers", names)
        object.__setattr__(self, "slots", slots)


@dataclass(frozen=True)
class LayerPlan:
    """Encoded plan for one layer served from a shared base.

    ``slot_coefficients`` has one row per shared-base slot, in slot order; each
    row is the coefficient applied to that slot for every input column of this
    layer, so the served output is ``base @ coefficients`` column-wise.
    """

    name: str
    group: str
    width: int
    input_dim: int
    rank: int
    slot_coefficients: Tuple[Tuple[Fraction, ...], ...]
    adapter_ranks: Tuple[int, ...]

    def coefficient_matrix(self) -> Matrix:
        """``dimension x input_dim`` coefficient matrix (one row per slot)."""
        return [[c for c in row] for row in self.slot_coefficients]


@dataclass(frozen=True)
class GroupPlan:
    """One shared adapter base plus the layers served from it."""

    name: str
    width: int
    dimension: int
    slots: int | None
    base_columns: Tuple[Tuple[Fraction, ...], ...]
    layers: Tuple[LayerPlan, ...]

    def base_matrix(self) -> Matrix:
        """``width x dimension`` matrix whose columns are the shared slots."""
        if not self.base_columns:
            return []
        return vectors_as_columns(self.base_columns)


@dataclass(frozen=True)
class Bundle:
    """Encoded deployment bundle in server load order."""

    groups: Tuple[GroupPlan, ...]
    format: str = "shared-adapter-bundle/1"

    @property
    def layer_order(self) -> Tuple[str, ...]:
        return tuple(layer.name for group in self.groups for layer in group.layers)

    @property
    def total_slots(self) -> int:
        return sum(group.dimension for group in self.groups)

    @property
    def total_coefficients(self) -> int:
        """Narrow-coefficient count a server stores beyond the shared bases."""
        return sum(
                len(layer.slot_coefficients) * layer.input_dim
                for group in self.groups
                for layer in group.layers
        )

    def group(self, name: str) -> GroupPlan:
        for group in self.groups:
            if group.name == name:
                return group
        raise KeyError(f"unknown group {name!r}")

    def layer(self, name: str) -> LayerPlan:
        for group in self.groups:
            for layer in group.layers:
                if layer.name == name:
                    return layer
        raise KeyError(f"unknown layer {name!r}")

    def base_for(self, layer_name: str) -> Tuple[Matrix, LayerPlan]:
        group = next(
                group for group in self.groups
                if any(layer.name == layer_name for layer in group.layers)
        )
        return group.base_matrix(), group.layer(layer_name)


# ---------------------------------------------------------------------------
# grouping helpers
# ---------------------------------------------------------------------------

def _stack_targets(layers: Sequence[LayerSpec]) -> Tuple[Matrix, List[str]]:
    """Horizontally concatenate every layer's target difference.

    All layers must share the same output width.  Each column gets a label
    naming the layer and its input index, for shortfall reporting.
    """
    widths = {layer.width for layer in layers}
    if len(widths) != 1:
        detail = ", ".join(f"{layer.name!r}={layer.width}" for layer in layers)
        raise PackingError(f"shared layers must have equal width; got {detail}")
    width = widths.pop()
    columns: List[List[Fraction]] = []
    labels: List[str] = []
    for layer in layers:
        target = layer.target_difference()
        if shape(target)[1] != layer.input_dim:
            raise PackingError(f"internal error: bad target shape for {layer.name!r}")
        for col in range(layer.input_dim):
            columns.append([target[row][col] for row in range(width)])
            labels.append(f"layer {layer.name!r} input column {col}")
    return vectors_as_columns(columns), labels


def _resolve_groups(
        layers: Sequence[LayerSpec],
        groups: Sequence[SharedGroup] | None,
        slots: int | None,
) -> List[SharedGroup]:
    layer_names = {layer.name for layer in layers}
    if len(layer_names) != len(layers):
        raise PackingError("duplicate layer names in input")
    if not groups:
        return [SharedGroup("shared", [layer.name for layer in layers], slots)]
    claimed: Dict[str, str] = {}
    resolved: List[SharedGroup] = []
    for index, group in enumerate(groups):
        if group.name in {g.name for g in resolved}:
            raise PackingError(f"duplicate group name {group.name!r}")
        for layer_name in group.layers:
            if layer_name not in layer_names:
                raise PackingError(
                        f"group {group.name!r} references unknown layer {layer_name!r}"
                )
            if layer_name in claimed:
                raise PackingError(
                        f"layer {layer_name!r} is claimed by both "
                        f"{claimed[layer_name]!r} and {group.name!r}"
                )
            claimed[layer_name] = group.name
        resolved.append(group)
    # Any layer not named in a group is served from its own one-layer base.
    for layer in layers:
        if layer.name not in claimed:
            resolved.append(SharedGroup(layer.name, [layer.name]))
    # Preserve input order: order groups by their first layer's position.
    order = {layer.name: index for index, layer in enumerate(layers)}
    resolved.sort(key=lambda group: order[group.layers[0]])
    return resolved


def _effective_slots(
        group: SharedGroup,
        layers: Sequence[LayerSpec],
        global_slots: int | None,
) -> int | None:
    """Resolve a group's column budget, most specific declaration first.

    Precedence: explicit ``SharedGroup.slots`` > smallest declared per-layer
    ``LayerSpec.slot_budget`` (only when every member declares one) > the
    global ``pack(..., slots=)`` fallback > unlimited (``None``).
    """
    if group.slots is not None:
        return group.slots
    budgets = [layer.slot_budget for layer in layers]
    if budgets and all(budget is not None for budget in budgets):
        return min(budgets)
    return global_slots


# ---------------------------------------------------------------------------
# building one group
# ---------------------------------------------------------------------------

def _build_group(
        group: SharedGroup,
        layers: Sequence[LayerSpec],
        slots: int | None,
) -> GroupPlan:
    if not layers:
        raise PackingError(f"group {group.name!r} has no layers")
    stacked, labels = _stack_targets(layers)
    basis: ColumnBasis = select_independent_columns(stacked)
    dimension = basis.dimension
    if slots is not None and dimension > slots:
        unfit = tuple(
                UnfitColumn(
                        source_column=column,
                        label=labels[column],
                        vector=basis.vectors[index],
                )
                for index, column in enumerate(basis.pivot_columns[slots:], start=slots)
        )
        raise InsufficientSlots(
                IndependentDirections(
                        slots=slots,
                        required_dimension=dimension,
                        layers=tuple(layer.name for layer in layers),
                        independent_columns=basis.pivot_columns,
                        unfit_columns=unfit,
                )
        )
    base_columns = [list(vector) for vector in basis.vectors]
    layer_plans: List[LayerPlan] = []
    for layer in layers:
        target = layer.target_difference()
        width = layer.width
        input_dim = layer.input_dim
        per_column: List[List[Fraction]] = []
        for col in range(input_dim):
            target_vector = [target[row][col] for row in range(width)]
            coefficients = solve_in_span(base_columns, target_vector)
            reproduced = linear_combination(base_columns, coefficients, size=width)
            if reproduced != target_vector:
                raise PackingError(
                        f"internal error: base does not reproduce {layer.name!r} "
                        f"input column {col}"
                )
            per_column.append(coefficients)
        # Encode slot-major: one row per base slot, coefficients for all inputs.
        slot_rows = tuple(
                tuple(per_column[col][slot] for col in range(input_dim))
                for slot in range(dimension)
        )
        layer_plans.append(
                LayerPlan(
                        name=layer.name,
                        group=group.name,
                        width=width,
                        input_dim=input_dim,
                        rank=rank(target),
                        slot_coefficients=slot_rows,
                        adapter_ranks=tuple(
                                rank(adapter.difference()) for adapter in layer.adapters
                        ),
                )
        )
    return GroupPlan(
            name=group.name,
            width=layers[0].width,
            dimension=dimension,
            slots=slots,
            base_columns=tuple(tuple(vector) for vector in base_columns),
            layers=tuple(layer_plans),
    )


# ---------------------------------------------------------------------------
# public entry points
# ---------------------------------------------------------------------------

def pack(
        layers: Sequence[LayerSpec],
        groups: Sequence[SharedGroup] | None = None,
        slots: int | None = None,
) -> Bundle:
    """Pack adapters into a shared-base deployment ``Bundle``.

    ``layers`` order is preserved as the server load order.  When ``groups`` is
    omitted, all layers form one shared group.  Layers named in no group are
    given their own one-layer base.

    Slot budgets resolve most-specific-first: ``SharedGroup.slots``, then the
    smallest ``LayerSpec.slot_budget`` when every member declares one, then the
    global ``slots`` argument.

    Raises ``InsufficientSlots`` when any group's exact minimal dimension
    exceeds its slot budget; the exception carries an ``IndependentDirections``
    diagnosis naming the mutually independent columns that do not fit.
    """
    layers = list(layers)
    if not layers:
        raise PackingError("at least one layer is required")
    resolved = _resolve_groups(layers, groups, slots)
    layer_by_name = {layer.name: layer for layer in layers}
    plans = []
    for group in resolved:
        members = [layer_by_name[name] for name in group.layers]
        plans.append(
                _build_group(
                        group,
                        members,
                        _effective_slots(group, members, slots),
                )
        )
    return Bundle(groups=tuple(plans))


def shared_dimension(layers: Sequence[LayerSpec]) -> int:
    """Exact minimal common column-space dimension across ``layers``."""
    if not layers:
        raise PackingError("at least one layer is required")
    stacked, _ = _stack_targets(layers)
    return select_independent_columns(stacked).dimension


def diagnose_group(
        layers: Sequence[LayerSpec],
        slots: int,
) -> IndependentDirections | None:
    """Non-raising shortfall check; ``None`` means the budget is sufficient."""
    if not layers:
        raise PackingError("at least one layer is required")
    stacked, labels = _stack_targets(layers)
    basis = select_independent_columns(stacked)
    if basis.dimension <= slots:
        return None
    unfit = tuple(
            UnfitColumn(
                    source_column=column,
                    label=labels[column],
                    vector=basis.vectors[index],
            )
            for index, column in enumerate(basis.pivot_columns[slots:], start=slots)
    )
    return IndependentDirections(
            slots=slots,
            required_dimension=basis.dimension,
            layers=tuple(layer.name for layer in layers),
            independent_columns=basis.pivot_columns,
            unfit_columns=unfit,
    )
