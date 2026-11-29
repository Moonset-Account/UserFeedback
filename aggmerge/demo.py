"""Demonstration: neighbourhood merges overflow, cancellation-first does not.

The dataset (four partitions, narrow budget of 8 bits per field)::

    index  weighted sum  weight   value        reduced width
    0      -117           6       -39/2        7
    1       114           8       57/4         7
    2       115         117       115/117      8
    3      -114         107      -114/107      8

    exact aggregate = (-117 + 114 + 115 - 114) / (6 + 8 + 117 + 107) = -1/119

Why local (adjacent) merging cannot work
----------------------------------------
An *adjacent* merge tree is one in which every intermediate node aggregates a
contiguous block of partitions.  All five such trees over these four
partitions overflow the 8-bit narrow field:

    tree                 overflowing node(s)        reduced width
    ((0,1),(2,3))        (2,3) = 1/224              9
    ((0,(1,2)),3)        (1,2) = 229/125,           9
                         (0,1,2) = 112/131          9
    (((0,1),2),3)        (0,1,2) = 112/131          9
    (0,((1,2),3))        (1,2) = 229/125,           9
                         (1,2,3) = 115/232          9
    (0,(1,(2,3)))        (2,3) = 1/224,             9
                         (1,2,3) = 115/232          9

The failure is the *denominator*: merging a weighted sum that does not share
all factors with the combined weight yields large primes (125, 131, 232, 224)
that no reduction can cancel.

Why cancellation-first merging works
------------------------------------
Merge partitions whose *numerators* nearly cancel first.  The classic crossing
tree pairs partitions 0 with 2 and 1 with 3::

    node (0,2): (-117 + 115) / (6 + 117) = -2/123     width 8
    node (1,3): ( 114 - 114) / (8 + 107) =  0/115     width 2  -> value 0
    root      : (-2 + 0) / (123 + 115)   = -1/119     width 8
    peak width 8, zero wide transfers

(Two other non-adjacent trees also stay narrow, but this is the one whose
first merges each cancel locally; the planner still has to consider
non-adjacent partitions at all, which a neighbourhood-only planner never
does.)

The final value ``-1/119`` is identical to the arbitrary-precision row-by-row
aggregate ``sum(s) / sum(w)``, and rounding it once to a 1/10000 grid by
half-even gives ``-21/2500`` (which is ``0.0084``, exactly representable).
"""

from __future__ import annotations

from fractions import Fraction
from typing import Dict, List, Optional

from .plan import (
    Partition,
    Plan,
    enumerate_merge_trees,
    plan_group,
    tree_is_adjacent,
    tree_leaves,
)
from .ratio import normalize, signed_bit_width
from .replay import reference_aggregate, replay_group, replay_plan

__all__ = [
    "CANCELLATION_EXAMPLE",
    "NARROW_WIDTH",
    "build_example",
    "node_widths",
    "adjacent_widths",
    "demonstrate",
    "render_report",
]

NARROW_WIDTH = 8

#: The teaching partitions, as plain integers so tests can rebuild them
#: without importing private helpers.
CANCELLATION_EXAMPLE: Dict[str, object] = {
    "sums": (-117, 114, 115, -114),
    "weights": (6, 8, 117, 107),
    "expected": "-1/119",
}


def build_example(narrow_width: int = NARROW_WIDTH) -> List[Partition]:
    """The four teaching partitions, with local widths sanity-checked."""

    parts = [
        Partition(weighted_sum=s, weight=w, name=f"p{i}")
        for i, (s, w) in enumerate(
            zip(CANCELLATION_EXAMPLE["sums"], CANCELLATION_EXAMPLE["weights"])
        )
    ]
    for part in parts:
        if part.width > narrow_width:
            raise AssertionError(
                f"{part.name} needs {part.width} bits, over narrow {narrow_width}"
            )
    return parts


def _subtree_nodes(tree) -> List[object]:
    if isinstance(tree, int):
        return []
    return _subtree_nodes(tree[0]) + _subtree_nodes(tree[1]) + [tree]


def node_widths(parts, tree) -> Dict[tuple, int]:
    """Reduced width of every internal node of ``tree``, keyed by leaf tuple."""

    widths: Dict[tuple, int] = {}
    for node in _subtree_nodes(tree):
        leaves = tree_leaves(node)
        weighted_sum = sum(parts[i].weighted_sum for i in leaves)
        weight = sum(parts[i].weight for i in leaves)
        num, den = normalize(weighted_sum, weight)
        widths[leaves] = max(signed_bit_width(num), signed_bit_width(den))
    return widths


def adjacent_widths(parts) -> Dict[object, int]:
    """Peak width of every adjacent merge tree, keyed by the tree itself."""

    result: Dict[object, int] = {}
    for tree in enumerate_merge_trees(len(parts)):
        if tree_is_adjacent(tree):
            result[tree] = max(node_widths(parts, tree).values())
    return result


def demonstrate(narrow_width: int = NARROW_WIDTH) -> dict:
    """Run the teaching example end to end and return a plain-data report."""

    parts = build_example(narrow_width)

    adjacent = adjacent_widths(parts)
    adjacent_detail = {
        _tree_str(tree): {
            "peak_width": width,
            "nodes": {
                _leaves_str(leaves): value
                for leaves, value in node_widths(parts, tree).items()
            },
        }
        for tree, width in adjacent.items()
    }
    adjacent_overflows = {
        name: info["peak_width"]
        for name, info in adjacent_detail.items()
        if info["peak_width"] > narrow_width
    }

    # Planning with no wide channel at all.
    plan = plan_group(
        parts,
        group="teaching-example",
        width_schedule=(narrow_width,),
        rounding="half_even",
        quantum=Fraction(1, 10000),
    )
    if not isinstance(plan, Plan):
        raise AssertionError("the teaching example must be plannable")
    replay = replay_plan(plan, width_schedule=(narrow_width,))
    truth = reference_aggregate(parts)

    # Every adjacent tree must be rejected by replay, and every non-adjacent
    # tree's verdict recorded so the report is honest about alternatives.
    tree_verdicts = []
    for tree in enumerate_merge_trees(len(parts)):
        try:
            replay_group(parts, tree, width_schedule=(narrow_width,))
            verdict = "legal"
            reason = ""
        except Exception as exc:  # noqa: BLE001 - record the rejection reason
            verdict = "rejected"
            reason = str(exc)
        tree_verdicts.append(
            {
                "tree": _tree_str(tree),
                "adjacent": tree_is_adjacent(tree),
                "peak_width": max(node_widths(parts, tree).values()),
                "verdict": verdict,
                "reason": reason,
            }
        )

    crossing = ((0, 2), (1, 3))
    crossing_widths = node_widths(parts, crossing)

    return {
        "narrow_width": narrow_width,
        "partitions": [
            {
                "index": i,
                "weighted_sum": part.weighted_sum,
                "weight": part.weight,
                "value": _frac(part.value),
                "width": part.width,
            }
            for i, part in enumerate(parts)
        ],
        "adjacent_peak_widths": {
            _tree_str(tree): width for tree, width in adjacent.items()
        },
        "adjacent_detail": adjacent_detail,
        "adjacent_overflows": adjacent_overflows,
        "all_adjacent_overflow": len(adjacent_overflows) == len(adjacent),
        "chosen_tree": _tree_str(plan.tree),
        "chosen_is_adjacent": tree_is_adjacent(plan.tree),
        "planned_cost": _frac(plan.cost),
        "planned_wide_transfers": plan.wide_transfers,
        "planned_peak_width": plan.peak_width,
        "planned_nodes": [
            {
                "leaves": list(node.leaves),
                "value": _frac(node.value),
                "width": node.width,
                "budget": node.budget,
                "channel": node.channel,
            }
            for node in plan.nodes
            if not node.is_leaf
        ],
        "crossing_tree": _tree_str(crossing),
        "crossing_widths": {
            _leaves_str(leaves): {"value": _frac(_node_value(parts, leaves)),
                                  "width": width}
            for leaves, width in crossing_widths.items()
        },
        "exact_value": _frac(plan.target),
        "rounded": _frac(plan.rounded),
        "rounding": plan.rounding,
        "quantum": _frac(plan.quantum),
        "reference_value": _frac(truth),
        "matches_reference": plan.target == truth == replay.exact_value,
        "replay_cost": _frac(replay.cost),
        "replay_wide_transfers": replay.wide_transfers,
        "replay_rounded": _frac(replay.rounded),
        "tree_verdicts": tree_verdicts,
    }


def _node_value(parts, leaves) -> Fraction:
    weighted_sum = sum(parts[i].weighted_sum for i in leaves)
    weight = sum(parts[i].weight for i in leaves)
    num, den = normalize(weighted_sum, weight)
    return Fraction(num, den)


def _leaves_str(leaves) -> str:
    return "(" + ",".join(str(i) for i in leaves) + ")"


def _tree_str(tree) -> str:
    if isinstance(tree, int):
        return str(tree)
    return f"({_tree_str(tree[0])},{_tree_str(tree[1])})"


def _frac(value: Optional[Fraction]) -> Optional[str]:
    if value is None:
        return None
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def render_report(report: dict) -> str:
    """Human-readable rendering of :func:`demonstrate`."""

    lines = [f"narrow width: {report['narrow_width']} bits", "partitions:"]
    for part in report["partitions"]:
        lines.append(
            f"  [{part['index']}] weighted_sum={part['weighted_sum']:>5}  "
            f"weight={part['weight']:>4}  value={part['value']:>9}  "
            f"width={part['width']}"
        )
    lines.append("")
    lines.append("adjacent merge trees: overflowing nodes (reduced width)")
    for tree, info in report["adjacent_detail"].items():
        wide = [
            f"{name}={width}" for name, width in info["nodes"].items()
            if width > report["narrow_width"]
        ]
        status = "OVERFLOW: " + ", ".join(wide) if wide else "fits"
        lines.append(f"  {tree:<18} peak={info['peak_width']:<2} {status}")
    lines.append(
        f"all adjacent trees overflow: {report['all_adjacent_overflow']}"
    )
    lines.append("")
    lines.append(f"crossing tree {report['crossing_tree']}:")
    for name, info in report["crossing_widths"].items():
        lines.append(f"  {name:<10} -> {info['value']:<10} width {info['width']}")
    lines.append("")
    lines.append(f"planner chose {report['chosen_tree']} "
                 f"(adjacent={report['chosen_is_adjacent']}, "
                 f"cost={report['planned_cost']}, "
                 f"wide={report['planned_wide_transfers']})")
    lines.append(
        f"exact aggregate {report['exact_value']} == reference "
        f"{report['reference_value']}: {report['matches_reference']}"
    )
    lines.append(
        f"rounded to {report['quantum']} by {report['rounding']}: "
        f"{report['rounded']} (replay: {report['replay_rounded']})"
    )
    lines.append("")
    lines.append("every tree's verdict from replay:")
    for item in report["tree_verdicts"]:
        tag = "ADJ " if item["adjacent"] else "NON "
        reason = item["reason"][:60] if item["reason"] else ""
        lines.append(
            f"  {tag}{item['tree']:<20} peak={item['peak_width']:<2} "
            f"{item['verdict']:<9} {reason}"
        )
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    print(render_report(demonstrate()))
