"""Merge-tree planning for exact weighted-ratio aggregation.

Model
-----
* Partition ``i`` has a local weighted sum ``s_i`` and weight ``w_i``; its
  value is the exact rational ``s_i / w_i``.  Denominators may differ between
  partitions, so local values are arbitrary rationals.
* Merging adds weighted sums and weights.  A merged node therefore carries the
  exact rational ``(sum of s) / (sum of w)``; carrying the pair keeps every
  merge exact even when the merged ratio would not fit any fixed field.
* Every node is reduced (:func:`aggmerge.ratio.normalize`) *before* its width
  is checked.  A node whose merged weight is zero has no ratio at all: such a
  tree is illegal (an alternative merge order is tried), and only a *total*
  weight of zero makes the whole group undefined.
* ``width_schedule[d]`` is the narrow integer bit width available at merge
  depth ``d``.  A node aggregating ``k`` partitions sits at depth ``k - 2``
  (merging two leaves is depth 0); the last entry covers all deeper nodes.
  Leaves are local records and are checked against ``width_schedule[0]``.
* A node whose reduced pair exceeds its narrow budget is legal only if its two
  children were explicitly listed as a ``wide`` pairing: it is then shipped
  over the wide field channel and the pairing's cost is charged.  Unlisted
  pairings cannot use the wide channel; a pairing listed with cost ``None`` is
  forbidden outright.
* The root must always land in the narrow field, so the verified aggregate is
  never itself a wide-channel transfer.
* Cost is the sum of wide-channel costs over all wide nodes.  Ties break by
  fewer wide transfers, then lower peak width, then a smaller *total* of node
  widths (which prefers cancelling early and keeping the whole pipeline
  narrow), and finally by canonical node order, so planning is deterministic.

Undefined groups
----------------
A group whose total weight is zero has no weighted ratio.  It is returned as
an :class:`UndefinedGroup` carrying a machine-readable ``reason`` and is never
planned.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .ratio import (
    RatioError,
    normalize,
    ratio_width,
    round_to_grid,
    signed_bit_width,
)

__all__ = [
    "Partition",
    "NodePlan",
    "Plan",
    "UndefinedGroup",
    "NoPlanError",
    "PairingError",
    "plan_merges",
    "plan_group",
    "enumerate_merge_trees",
    "tree_is_adjacent",
    "tree_leaves",
    "tree_depth",
    "plan_to_dict",
]

_MISSING = object()


# ---------------------------------------------------------------------------
# Data records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Partition:
    """One partition's local weighted sum and weight.

    A weight of zero is representable (it records an empty-weight partition),
    but such a partition has no local value: :attr:`value` and :attr:`width`
    raise :class:`ZeroWeightError`.  Planning a group containing one returns an
    :class:`UndefinedGroup` with an explicit reason rather than failing
    opaquely.
    """

    weighted_sum: int
    weight: int
    name: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.weighted_sum, bool) or not isinstance(self.weighted_sum, int):
            raise TypeError("weighted_sum must be an int")
        if isinstance(self.weight, bool) or not isinstance(self.weight, int):
            raise TypeError("weight must be an int")

    @property
    def is_defined(self) -> bool:
        return self.weight != 0

    @property
    def value(self) -> Fraction:
        num, den = normalize(self.weighted_sum, self.weight)
        return Fraction(num, den)

    @property
    def width(self) -> int:
        return ratio_width(self.weighted_sum, self.weight)


@dataclass(frozen=True)
class NodePlan:
    """Execution record for one node of a plan (leaf or merge)."""

    leaves: Tuple[int, ...]
    weighted_sum: int
    weight: int
    num: int
    den: int
    width: int
    budget: int
    depth: int
    is_leaf: bool
    channel: str  # "narrow" or "wide"

    @property
    def value(self) -> Fraction:
        return Fraction(self.num, self.den)


@dataclass
class Plan:
    """A fully legal merge plan for one group."""

    group: str
    tree: object
    partitions: Tuple[Partition, ...]
    nodes: List[NodePlan]
    cost: Fraction
    wide_transfers: int
    peak_width: int
    target: Fraction
    rounded: Fraction
    rounding: str
    quantum: Fraction

    @property
    def root(self) -> NodePlan:
        return self.nodes[-1]

    def to_dict(self) -> dict:
        return plan_to_dict(self)


@dataclass(frozen=True)
class UndefinedGroup:
    """A group with no defined value, plus an explicit machine reason."""

    group: str
    reason: str
    detail: str
    total_weight: int
    partitions: Tuple[Partition, ...]

    def to_dict(self) -> dict:
        return {
            "group": self.group,
            "status": "undefined",
            "reason": self.reason,
            "detail": self.detail,
            "total_weight": self.total_weight,
            "partitions": [
                {"name": p.name, "weighted_sum": p.weighted_sum, "weight": p.weight}
                for p in self.partitions
            ],
        }


class NoPlanError(ValueError):
    """No legal merge tree exists for the given constraints."""

    def __init__(self, message: str, diagnostics: Optional[dict] = None) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics or {}


class PairingError(RatioError):
    """Invalid pairing / wide-channel constraint description."""


# ---------------------------------------------------------------------------
# Tree utilities
# ---------------------------------------------------------------------------


def enumerate_merge_trees(n: int) -> List[object]:
    """Every labelled full binary merge tree over ``n`` partitions.

    Trees are nested tuples of leaf indices.  Each split keeps the
    lowest-numbered remaining leaf on the left, so mirror duplicates never
    appear: for ``n == 4`` there are exactly 15 trees.
    """

    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("n must be an int")
    if n < 1:
        raise ValueError("need at least one partition")
    if n == 1:
        return [0]
    out: List[object] = []
    _build(tuple(range(n)), out)
    return out


def _build(leaves: Tuple[int, ...], out: List[object]) -> None:
    if len(leaves) == 1:
        out.append(leaves[0])
        return
    first, rest = leaves[0], leaves[1:]
    for size in range(len(rest) + 1):
        for combo in itertools.combinations(rest, size):
            left = (first,) + combo
            right = tuple(x for x in rest if x not in combo)
            if not right:
                continue
            left_trees: List[object] = []
            right_trees: List[object] = []
            _build(left, left_trees)
            _build(right, right_trees)
            for ltree in left_trees:
                for rtree in right_trees:
                    out.append((ltree, rtree))


def tree_leaves(tree: object) -> Tuple[int, ...]:
    if isinstance(tree, int):
        return (tree,)
    if not isinstance(tree, tuple) or len(tree) != 2:
        raise TypeError(f"not a merge tree: {tree!r}")
    return tree_leaves(tree[0]) + tree_leaves(tree[1])


def _internal_nodes(tree: object) -> List[Tuple]:
    """Post-order internal nodes: children appear before their parent."""

    if isinstance(tree, int):
        return []
    return _internal_nodes(tree[0]) + _internal_nodes(tree[1]) + [tree]


def tree_is_adjacent(tree: object) -> bool:
    """True when every internal node covers a contiguous index range."""

    def contiguous(node: object) -> bool:
        if isinstance(node, int):
            return True
        leaves = sorted(tree_leaves(node))
        in_order = leaves == list(range(leaves[0], leaves[0] + len(leaves)))
        return in_order and contiguous(node[0]) and contiguous(node[1])

    return contiguous(tree)


def tree_depth(tree: object) -> int:
    """Number of merge levels in the tree (a single leaf has depth 0)."""

    if isinstance(tree, int):
        return 0
    return 1 + max(tree_depth(tree[0]), tree_depth(tree[1]))


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def plan_group(
    partitions: Sequence[Partition],
    *,
    group: str = "",
    width_schedule: Sequence[int] = (8,),
    pairings: Optional[Dict] = None,
    rounding: str = "half_even",
    quantum: Fraction = Fraction(1),
    max_partitions: int = 8,
) -> "Plan | UndefinedGroup":
    """Plan the cheapest legal merge tree for one group.

    Parameters
    ----------
    partitions:
        Local ``Partition`` records.  Weights may be negative; only a *total*
        weight of zero makes the group undefined.
    width_schedule:
        Narrow integer widths per merge depth (see module docstring).
    pairings:
        ``{((left leaves...), (right leaves...)): cost}``; cost is an
        int/Fraction, or ``None`` to forbid the pairing's wide channel.  A
        pairing that is absent cannot use the wide channel.
    rounding, quantum:
        Final target rounding, applied exactly once to the exact root.
    """

    parts = tuple(partitions)
    if not parts:
        raise RatioError("at least one partition is required")
    if len(parts) > max_partitions:
        raise RatioError(
            f"too many partitions ({len(parts)}); the enumeration cap is "
            f"{max_partitions}"
        )
    schedule = _validate_budgets(width_schedule)
    wide_costs = _normalize_pairings(pairings)

    empty_weight = [i for i, part in enumerate(parts) if part.weight == 0]
    if empty_weight:
        return _undefined_group(group, parts, empty_weight)

    total_weight = sum(p.weight for p in parts)
    if total_weight == 0:
        return _undefined_group(group, parts)

    # A leaf wider than the narrowest budget can never be shipped at all.
    for index, part in enumerate(parts):
        if part.width > schedule[0]:
            raise NoPlanError(
                f"partition {index} needs {part.width} bits but the narrow "
                f"budget is {schedule[0]}",
                {"partition": index, "width": part.width, "budget": schedule[0]},
            )

    best: Optional[Plan] = None
    best_key = None
    for tree in enumerate_merge_trees(len(parts)):
        outcome = _evaluate(tree, parts, schedule, wide_costs)
        if outcome is None:
            continue
        cost, nodes, peak, wide = outcome
        width_total = sum(node.width for node in nodes if not node.is_leaf)
        key = (cost, wide, peak, width_total, tuple(node.leaves for node in nodes))
        if best_key is None or key < best_key:
            best = _make_plan(group, tree, parts, nodes, cost, wide, peak)
            best_key = key

    if best is None:
        raise NoPlanError(
            "no legal merge tree fits the narrow width budgets and the "
            "permitted wide fields",
            _diagnose(parts, schedule, wide_costs),
        )

    total_sum = sum(p.weighted_sum for p in parts)
    target = Fraction(*normalize(total_sum, total_weight))
    best.target = target
    best.rounded = round_to_grid(target, Fraction(quantum), rounding)
    best.rounding = rounding
    best.quantum = Fraction(quantum)
    return best


plan_merges = plan_group


def _diagnose(
    parts: Tuple[Partition, ...],
    schedule: Sequence[int],
    wide_costs: Dict[frozenset, Optional[Fraction]],
) -> dict:
    """Summarise why no tree was legal, for the NoPlanError diagnostics."""

    leaves_over = [
        {"partition": i, "width": p.width}
        for i, p in enumerate(parts)
        if p.width > schedule[0]
    ]
    pair_widths = {}
    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            w = _merge_width(parts, (i, j))
            pair_widths[f"{i},{j}"] = w
    return {
        "width_schedule": list(schedule),
        "partitions": len(parts),
        "trees_tried": len(enumerate_merge_trees(len(parts))),
        "leaves_over_budget": leaves_over,
        "pair_widths": pair_widths,
        "permitted_pairings": sorted(
            "|".join(str(x) for x in k) for k in wide_costs
        ),
        "root_width": _merge_width(parts, range(len(parts))),
    }


def _merge_width(parts: Tuple[Partition, ...], leaves: Iterable[int]) -> Optional[int]:
    leaves = tuple(leaves)
    weighted_sum = sum(parts[i].weighted_sum for i in leaves)
    weight = sum(parts[i].weight for i in leaves)
    if weight == 0:
        return None
    num, den = normalize(weighted_sum, weight)
    return max(signed_bit_width(num), signed_bit_width(den))


def _make_plan(group, tree, parts, nodes, cost, wide, peak) -> Plan:
    return Plan(
        group=group,
        tree=tree,
        partitions=tuple(parts),
        nodes=list(nodes),
        cost=cost,
        wide_transfers=wide,
        peak_width=peak,
        target=Fraction(0),
        rounded=Fraction(0),
        rounding="half_even",
        quantum=Fraction(1),
    )


def _validate_budgets(width_schedule: Sequence[int]) -> Tuple[int, ...]:
    if not width_schedule:
        raise RatioError("width_schedule must not be empty")
    schedule = []
    for entry in width_schedule:
        if isinstance(entry, bool) or not isinstance(entry, int) or entry < 1:
            raise RatioError(f"invalid narrow width budget: {entry!r}")
        schedule.append(entry)
    return tuple(schedule)


def _exact_cost(value, name: str) -> Fraction:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int or Fraction, not bool")
    if isinstance(value, (int, Fraction)):
        cost = Fraction(value)
        if cost < 0:
            raise RatioError(f"{name} must be non-negative")
        return cost
    raise TypeError(f"{name} must be an int or Fraction")


def _normalize_pairings(pairings) -> Dict[frozenset, Optional[Fraction]]:
    """Canonicalise pairing keys to ``frozenset({left, right})``."""

    result: Dict[frozenset, Optional[Fraction]] = {}
    if not pairings:
        return result
    for key, cost in pairings.items():
        if not isinstance(key, (tuple, list)) or len(key) != 2:
            raise PairingError(
                "each pairing key must be a pair of leaf-index collections"
            )
        try:
            left = tuple(sorted(int(x) for x in key[0]))
            right = tuple(sorted(int(x) for x in key[1]))
        except (TypeError, ValueError) as exc:
            raise PairingError(f"invalid pairing key: {key!r}") from exc
        if not left or not right or set(left) & set(right):
            raise PairingError("pairing sides must be non-empty and disjoint")
        normalized = frozenset((left, right))
        result[normalized] = (
            None if cost is None else _exact_cost(cost, "pairing cost")
        )
    return result


def _undefined_group(
    group: str,
    parts: Tuple[Partition, ...],
    empty_weight: Optional[Sequence[int]] = None,
) -> UndefinedGroup:
    if empty_weight:
        indices = ", ".join(str(i) for i in empty_weight)
        return UndefinedGroup(
            group=group,
            reason="empty_weight",
            detail=(
                f"partition(s) {indices} have zero weight, so those local "
                "weighted ratios s/w have a zero denominator; the group has no "
                "value"
            ),
            total_weight=sum(p.weight for p in parts),
            partitions=parts,
        )
    positive = sum(p.weight for p in parts if p.weight > 0)
    negative = sum(p.weight for p in parts if p.weight < 0)
    return UndefinedGroup(
        group=group,
        reason="zero_total_weight",
        detail=(
            "total weight is zero, so the weighted ratio s/w has a zero "
            f"denominator (positive weights {positive} and negative weights "
            f"{negative} cancel exactly); no value is defined"
        ),
        total_weight=0,
        partitions=parts,
    )


# ---------------------------------------------------------------------------
# Exact evaluation of one tree
# ---------------------------------------------------------------------------


def _budget(depth: int, schedule: Sequence[int]) -> int:
    return schedule[min(depth, len(schedule) - 1)]


def _evaluate(
    tree: object,
    parts: Tuple[Partition, ...],
    schedule: Sequence[int],
    wide_costs: Dict[frozenset, Optional[Fraction]],
) -> Optional[Tuple[Fraction, List[NodePlan], int, int]]:
    """Exact evaluation of one tree; ``None`` means the tree is illegal."""

    aggregate: Dict[Tuple[int, ...], Tuple[int, int]] = {}

    def fill(node: object) -> None:
        if isinstance(node, int):
            part = parts[node]
            aggregate[(node,)] = (part.weighted_sum, part.weight)
            return
        fill(node[0])
        fill(node[1])
        left = aggregate[tree_leaves(node[0])]
        right = aggregate[tree_leaves(node[1])]
        aggregate[tree_leaves(node)] = (left[0] + right[0], left[1] + right[1])

    fill(tree)

    nodes: List[NodePlan] = []
    cost = Fraction(0)
    peak = 0
    wide_count = 0

    for index, part in enumerate(parts):
        num, den = normalize(part.weighted_sum, part.weight)
        width = max(signed_bit_width(num), signed_bit_width(den))
        budget = schedule[0]
        peak = max(peak, width)
        nodes.append(
            NodePlan(
                leaves=(index,),
                weighted_sum=part.weighted_sum,
                weight=part.weight,
                num=num,
                den=den,
                width=width,
                budget=budget,
                depth=-1,
                is_leaf=True,
                channel="narrow",
            )
        )

    for node in _internal_nodes(tree):
        leaves = tree_leaves(node)
        weighted_sum, weight = aggregate[leaves]
        if weight == 0:
            # This subtree's weight cancels to zero, so its ratio has no
            # value; this particular merge order is unusable.
            return None
        num, den = normalize(weighted_sum, weight)
        width = max(signed_bit_width(num), signed_bit_width(den))
        depth = len(leaves) - 2
        budget = _budget(depth, schedule)
        channel = "narrow"
        if width > budget:
            pairing = wide_costs.get(
                frozenset((tree_leaves(node[0]), tree_leaves(node[1]))), _MISSING
            )
            if pairing is _MISSING or pairing is None:
                return None
            channel = "wide"
            cost += pairing
            wide_count += 1
        peak = max(peak, width)
        nodes.append(
            NodePlan(
                leaves=leaves,
                weighted_sum=weighted_sum,
                weight=weight,
                num=num,
                den=den,
                width=width,
                budget=budget,
                depth=depth,
                is_leaf=False,
                channel=channel,
            )
        )

    if nodes[-1].channel != "narrow":
        # The verified aggregate must land in the narrow field.
        return None
    return cost, nodes, peak, wide_count


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def plan_to_dict(plan: Plan) -> dict:
    root = plan.root
    return {
        "group": plan.group,
        "status": "ok",
        "tree": _tree_repr(plan.tree),
        "cost": _frac(plan.cost),
        "wide_transfers": plan.wide_transfers,
        "peak_width": plan.peak_width,
        "target": _frac(plan.target),
        "rounded": _frac(plan.rounded),
        "rounding": plan.rounding,
        "quantum": _frac(plan.quantum),
        "root": {
            "num": root.num,
            "den": root.den,
            "width": root.width,
            "value": _frac(root.value),
        },
        "nodes": [
            {
                "leaves": list(node.leaves),
                "weighted_sum": node.weighted_sum,
                "weight": node.weight,
                "num": node.num,
                "den": node.den,
                "width": node.width,
                "budget": node.budget,
                "depth": node.depth,
                "is_leaf": node.is_leaf,
                "channel": node.channel,
                "value": _frac(node.value),
            }
            for node in plan.nodes
        ],
    }


def _tree_repr(tree: object) -> object:
    if isinstance(tree, int):
        return tree
    return (_tree_repr(tree[0]), _tree_repr(tree[1]))


def _frac(value: Optional[Fraction]) -> Optional[str]:
    if value is None:
        return None
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"
