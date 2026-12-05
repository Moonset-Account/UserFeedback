"""JSON-safe serialization of :class:`Strategy` trees.

Receipts may be strings, numbers, booleans, ``None`` or the
:data:`UNAVAILABLE` sentinel; they are encoded as typed objects so that
round-tripping preserves their kind.  The format is intentionally simple and
versioned by the ``format`` field.
"""

from __future__ import annotations

import json
from typing import Any

from .model import (
    UNAVAILABLE,
    UNAVAILABLE_CODE,
    DecisionNode,
    Strategy,
    UnavailableReceipt,
    is_unavailable,
)

__all__ = ["strategy_to_dict", "strategy_from_dict", "strategy_to_json", "strategy_from_json"]

FORMAT = "verification-strategy/1"


def encode_receipt(receipt: Any) -> dict[str, Any]:
    if isinstance(receipt, UnavailableReceipt) or receipt is UNAVAILABLE:
        return {"kind": "unavailable"}
    if isinstance(receipt, str):
        return {"kind": "str", "value": receipt}
    if isinstance(receipt, bool):
        return {"kind": "bool", "value": receipt}
    if isinstance(receipt, int):
        return {"kind": "int", "value": receipt}
    if isinstance(receipt, float):
        return {"kind": "float", "value": receipt}
    if receipt is None:
        return {"kind": "null"}
    raise TypeError(
        f"cannot JSON-serialize receipt of type {type(receipt).__name__}: {receipt!r}; "
        "use str/int/float/bool/None answers or UNAVAILABLE"
    )


def decode_receipt(encoded: dict[str, Any]) -> Any:
    kind = encoded["kind"]
    if kind == "unavailable":
        return UNAVAILABLE
    if kind in ("str", "bool", "int", "float"):
        return encoded["value"]
    if kind == "null":
        return None
    raise ValueError(f"unknown receipt encoding kind {kind!r}")


def _node_to_dict(node: DecisionNode) -> dict[str, Any]:
    return {
        "candidates": list(node.candidates),
        "challenge": node.challenge,
        "confirm": node.confirm,
        "note": node.note,
        "outcomes": [
            {"receipt": encode_receipt(receipt), "node": _node_to_dict(child)}
            for receipt, child in node.outcomes.items()
        ],
    }


def _node_from_dict(data: dict[str, Any]) -> DecisionNode:
    node = DecisionNode(
        candidates=tuple(data["candidates"]),
        challenge=data.get("challenge"),
        confirm=data.get("confirm"),
        note=data.get("note", ""),
    )
    for item in data.get("outcomes", []):
        receipt = decode_receipt(item["receipt"])
        node.outcomes[receipt] = _node_from_dict(item["node"])
    return node


def strategy_to_dict(strategy: Strategy) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "name": strategy.name,
        "worst_case_cost": strategy.worst_case_cost,
        "worst_case_rounds": strategy.worst_case_rounds,
        "unavailable_limit": strategy.unavailable_limit,
        "charge_unavailable": strategy.charge_unavailable,
        "costs": {str(k): v for k, v in strategy.costs.items()},
        "root": _node_to_dict(strategy.root),
    }


def strategy_from_dict(data: dict[str, Any]) -> Strategy:
    if data.get("format") != FORMAT:
        raise ValueError(
            f"unsupported strategy format {data.get('format')!r}; expected {FORMAT!r}"
        )
    costs = {k: v for k, v in data.get("costs", {}).items()}
    return Strategy(
        root=_node_from_dict(data["root"]),
        worst_case_cost=data["worst_case_cost"],
        worst_case_rounds=data["worst_case_rounds"],
        costs=costs,
        unavailable_limit=data.get("unavailable_limit"),
        name=data.get("name"),
        charge_unavailable=bool(data.get("charge_unavailable", True)),
    )


def strategy_to_json(strategy: Strategy, *, indent: int | None = 2) -> str:
    return json.dumps(strategy_to_dict(strategy), ensure_ascii=False, indent=indent)


def strategy_from_json(text: str) -> Strategy:
    return strategy_from_dict(json.loads(text))


# Re-exported for callers that want the reserved string code.
_ = UNAVAILABLE_CODE
