"""Deterministic replay of a planned merge tree.

Replay re-executes a plan from the raw partition records, independently of the
planner's node bookkeeping, and verifies every invariant:

* each node's reduced ``num/den`` equals the exact subset aggregate;
* each narrow node fits its depth's integer budget;
* each wide node was explicitly authorised by a pairing entry, and its cost is
  charged exactly once;
* the summed wide cost equals the planned cost, and the wide transfers equal
  the planned count;
* the root lands in the narrow field and equals the arbitrary-precision
  row-by-row aggregate ``sum(s) / sum(w)``;
* the recorded target rounding equals rounding the exact root exactly once.

Any mismatch raises :class:`ReplayError`.  Nothing is silently coerced.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from .plan import (
    Partition,
    Plan,
    _normalize_pairings,
    tree_leaves,
)
from .ratio import normalize, round_to_grid, signed_bit_width

__all__ = [
    "ReplayError",
    "ReplayNode",
    "ReplayResult",
    "replay_plan",
    "replay_group",
    "reference_aggregate",
    "ZeroWeightReference",
]


class ReplayError(RuntimeError):
    """A plan or tree failed verification during replay."""


class ZeroWeightReference(ValueError):
    """The reference aggregate is undefined because the total weight is 0."""


@dataclass(frozen=True)
class ReplayNode:
    leaves: Tuple[int, ...]
    weighted_sum: int
    weight: int
    num: int
    den: int
    width: int
    depth: int
    budget: int
    is_leaf: bool
    channel: str
    cost: Fraction


@dataclass
class ReplayResult:
    group: str
    nodes: List[ReplayNode]
    cost: Fraction
    wide_transfers: int
    peak_width: int
    exact_value: Fraction
    rounded: Fraction
    rounding: str
    quantum: Fraction

    @property
    def root(self) -> ReplayNode:
        return self.nodes[-1]

    def to_dict(self) -> dict:
        return {
            "group": self.group,
            "status": "replayed",
            "cost": _frac(self.cost),
            "wide_transfers": self.wide_transfers,
            "peak_width": self.peak_width,
            "exact_value": _frac(self.exact_value),
            "rounded": _frac(self.rounded),
            "rounding": self.rounding,
            "quantum": _frac(self.quantum),
            "nodes": [
                {
                    "leaves": list(node.leaves),
                    "num": node.num,
                    "den": node.den,
                    "width": node.width,
                    "depth": node.depth,
                    "budget": node.budget,
                    "is_leaf": node.is_leaf,
                    "channel": node.channel,
                    "cost": _frac(node.cost),
                }
                for node in self.nodes
            ],
        }


def reference_aggregate(partitions: Sequence[Partition]) -> Fraction:
    """Arbitrary-precision row-by-row aggregate ``sum(s) / sum(w)``.

    Every local value is exact, so the ground truth is the ratio of the summed
    weighted sums to the summed weights -- *not* the sum of the local ratios.
    This is what any merge plan must reproduce.
    """

    total_sum = 0
    total_weight = 0
    for part in partitions:
        if part.weight == 0:
            raise ZeroWeightReference(
                "a partition has zero weight; its local ratio has no value"
            )
        total_sum += part.weighted_sum
        total_weight += part.weight
    if total_weight == 0:
        raise ZeroWeightReference(
            "total weight is zero; the row-by-row aggregate has no value"
        )
    num, den = normalize(total_sum, total_weight)
    return Fraction(num, den)


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------


def replay_plan(
    plan: Plan,
    *,
    width_schedule: Optional[Sequence[int]] = None,
    pairings=None,
    rounding: Optional[str] = None,
    quantum: Optional[Fraction] = None,
) -> ReplayResult:
    """Re-execute ``plan`` and verify it reproduces the recorded plan exactly.

    In addition to re-deriving every node from raw inputs, the replayed cost,
    wide-transfer count, per-node values and final rounded value must match
    the plan's records; any divergence raises :class:`ReplayError`.
    """

    schedule = tuple(width_schedule) if width_schedule is not None else _infer_schedule(plan)
    result = replay_group(
        plan.partitions,
        plan.tree,
        group=plan.group,
        width_schedule=schedule,
        pairings=pairings,
        rounding=rounding if rounding is not None else plan.rounding,
        quantum=quantum if quantum is not None else plan.quantum,
    )
    _compare_with_plan(plan, result)
    return result


def _compare_with_plan(plan: Plan, result: ReplayResult) -> None:
    if result.exact_value != plan.target:
        raise ReplayError(
            f"replayed value {result.exact_value} != planned target {plan.target}"
        )
    if result.rounded != plan.rounded:
        raise ReplayError(
            f"replayed rounded {result.rounded} != planned rounded {plan.rounded}"
        )
    if result.cost != plan.cost:
        raise ReplayError(f"replayed cost {result.cost} != planned cost {plan.cost}")
    if result.wide_transfers != plan.wide_transfers:
        raise ReplayError(
            f"replayed wide transfers {result.wide_transfers} != planned "
            f"{plan.wide_transfers}"
        )
    if len(result.nodes) != len(plan.nodes):
        raise ReplayError(
            f"replayed {len(result.nodes)} nodes but plan recorded {len(plan.nodes)}"
        )
    for planned, replayed in zip(plan.nodes, result.nodes):
        if planned.leaves != replayed.leaves:
            raise ReplayError(
                f"node order mismatch: planned {planned.leaves} vs "
                f"replayed {replayed.leaves}"
            )
        if (planned.num, planned.den) != (replayed.num, replayed.den):
            raise ReplayError(
                f"node {planned.leaves} differs: planned "
                f"{planned.num}/{planned.den} vs replayed "
                f"{replayed.num}/{replayed.den}"
            )
        if planned.width != replayed.width:
            raise ReplayError(
                f"node {planned.leaves} width differs: planned "
                f"{planned.width} vs replayed {replayed.width}"
            )
        if planned.channel != replayed.channel:
            raise ReplayError(
                f"node {planned.leaves} channel differs: planned "
                f"{planned.channel} vs replayed {replayed.channel}"
            )


def replay_group(
    partitions: Sequence[Partition],
    tree: object,
    *,
    group: str = "",
    width_schedule: Sequence[int] = (8,),
    pairings=None,
    rounding: str = "half_even",
    quantum: Fraction = Fraction(1),
) -> ReplayResult:
    """Replay ``tree`` over ``partitions`` and verify all invariants."""

    parts = tuple(partitions)
    if not parts:
        raise ReplayError("cannot replay an empty partition set")
    if not width_schedule:
        raise ReplayError("width_schedule must not be empty")
    schedule = tuple(int(x) for x in width_schedule)
    if any(x < 1 for x in schedule):
        raise ReplayError("width budgets must be positive integers")
    wide_costs = _normalize_pairings(pairings)

    tree_leaf_set = tree_leaves(tree)
    if len(tree_leaf_set) != len(parts) or set(tree_leaf_set) != set(range(len(parts))):
        raise ReplayError(
            f"tree leaves {tree_leaf_set} must cover each partition exactly once"
        )

    total_weight = sum(p.weight for p in parts)
    if total_weight == 0:
        raise ReplayError("total weight is zero; the group has no defined value")
    if any(p.weight == 0 for p in parts):
        raise ReplayError(
            "a partition has zero weight; its local ratio has no value"
        )

    nodes: List[ReplayNode] = []
    for index, part in enumerate(parts):
        num, den = normalize(part.weighted_sum, part.weight)
        width = max(signed_bit_width(num), signed_bit_width(den))
        budget = schedule[0]
        if width > budget:
            raise ReplayError(
                f"leaf {index} has width {width} > narrow budget {budget}"
            )
        nodes.append(
            ReplayNode(
                leaves=(index,),
                weighted_sum=part.weighted_sum,
                weight=part.weight,
                num=num,
                den=den,
                width=width,
                depth=-1,
                budget=budget,
                is_leaf=True,
                channel="narrow",
                cost=Fraction(0),
            )
        )

    state = _Cost()
    _replay_node(tree, parts, schedule, wide_costs, nodes, state)

    total_sum = sum(p.weighted_sum for p in parts)
    num, den = normalize(total_sum, total_weight)
    root = nodes[-1]
    if (root.num, root.den) != (num, den):
        raise ReplayError(
            f"root value {root.num}/{root.den} != exact aggregate {num}/{den}"
        )
    if root.channel != "narrow":
        raise ReplayError("root was shipped over the wide channel")

    exact = Fraction(num, den)
    rounded = round_to_grid(exact, Fraction(quantum), rounding)

    return ReplayResult(
        group=group,
        nodes=nodes,
        cost=state.cost,
        wide_transfers=state.wide,
        peak_width=max(node.width for node in nodes),
        exact_value=exact,
        rounded=rounded,
        rounding=rounding,
        quantum=Fraction(quantum),
    )


class _Cost:
    __slots__ = ("cost", "wide")

    def __init__(self) -> None:
        self.cost = Fraction(0)
        self.wide = 0


def _replay_node(
    node: object,
    parts: Tuple[Partition, ...],
    schedule: Sequence[int],
    wide_costs: Dict[frozenset, Optional[Fraction]],
    nodes: List[ReplayNode],
    state: _Cost,
) -> Tuple[int, int]:
    """Post-order replay; return exact ``(weighted_sum, weight)``."""

    if isinstance(node, int):
        return parts[node].weighted_sum, parts[node].weight

    left = _replay_node(node[0], parts, schedule, wide_costs, nodes, state)
    right = _replay_node(node[1], parts, schedule, wide_costs, nodes, state)
    weighted_sum = left[0] + right[0]
    weight = left[1] + right[1]
    if weight == 0:
        raise ReplayError(
            f"node {tree_leaves(node)} has total weight zero, so its weighted "
            "ratio has no value"
        )
    num, den = normalize(weighted_sum, weight)
    width = max(signed_bit_width(num), signed_bit_width(den))
    leaves = tree_leaves(node)
    depth = len(leaves) - 2
    budget = schedule[min(depth, len(schedule) - 1)]

    channel = "narrow"
    node_cost = Fraction(0)
    if width > budget:
        pairing = wide_costs.get(
            frozenset((tree_leaves(node[0]), tree_leaves(node[1])))
        )
        if pairing is None:
            raise ReplayError(
                f"node {leaves} needs {width} bits > narrow budget {budget} "
                "and has no permitted wide field"
            )
        channel = "wide"
        node_cost = pairing
        state.cost += node_cost
        state.wide += 1

    nodes.append(
        ReplayNode(
            leaves=leaves,
            weighted_sum=weighted_sum,
            weight=weight,
            num=num,
            den=den,
            width=width,
            depth=depth,
            budget=budget,
            is_leaf=False,
            channel=channel,
            cost=node_cost,
        )
    )
    return weighted_sum, weight


def _infer_schedule(plan: Plan) -> Tuple[int, ...]:
    """Rebuild a width schedule reproducing the plan's per-depth budgets."""

    by_depth: Dict[int, int] = {}
    for node in plan.nodes:
        if node.depth >= 0:
            by_depth.setdefault(node.depth, node.budget)
    leaf_budget = plan.nodes[0].budget if plan.nodes else 8
    if not by_depth:
        return (leaf_budget,)
    deepest = max(by_depth)
    schedule = [by_depth.get(depth, by_depth[deepest]) for depth in range(deepest + 1)]
    return tuple(schedule)


def _frac(value: Optional[Fraction]) -> Optional[str]:
    if value is None:
        return None
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"
