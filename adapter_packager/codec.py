"""Loss-free text encoding of a packed bundle.

The bundle is written as JSON in server load order: each shared group (base
columns, dimension) is emitted immediately followed by every layer that draws
on it (one coefficient row per slot, in slot order).  All numbers are canonical
rational strings (``"-7/4"`` or ``"5"``), so decoding reproduces the exact
same rational values with no rounding.

The decoded ``Bundle`` is structurally identical to ``pack``'s output, which
means it can be handed straight to ``load_bundle`` for serving.
"""

from __future__ import annotations

import json
from fractions import Fraction
from typing import Any, Dict, List

from .pack import Bundle, GroupPlan, LayerPlan
from .rational import Rational


FORMAT = "shared-adapter-bundle/1"


def _num(value: Fraction) -> str:
    return Rational(value).to_json()


def _decode_num(text: Any) -> Fraction:
    return Rational(text).fraction()


def _decode_vector(entries) -> List[Fraction]:
    return [_decode_num(v) for v in entries]


def bundle_to_dict(bundle: Bundle) -> Dict[str, Any]:
    """Convert a ``Bundle`` into a JSON-ready dict in server load order."""
    groups: List[Dict[str, Any]] = []
    for group in bundle.groups:
        base_rows = [
                [_num(group.base_columns[col][row]) for col in range(group.dimension)]
                for row in range(group.width)
        ]
        layers: List[Dict[str, Any]] = []
        for layer in group.layers:
            layers.append(
                    {
                            "name": layer.name,
                            "group": layer.group,
                            "width": layer.width,
                            "input_dim": layer.input_dim,
                            "rank": layer.rank,
                            "adapter_ranks": list(layer.adapter_ranks),
                            "coefficients": [
                                    [_num(v) for v in row]
                                    for row in layer.slot_coefficients
                            ],
                            "coefficient_layout": "slot-major",
                    }
            )
        groups.append(
                {
                        "name": group.name,
                        "width": group.width,
                        "dimension": group.dimension,
                        "slots": group.slots,
                        "base_columns": base_rows,
                        "layers": layers,
                }
        )
    return {"format": FORMAT, "groups": groups}


def bundle_from_dict(payload: Dict[str, Any]) -> Bundle:
    """Reconstruct a ``Bundle`` from ``bundle_to_dict`` output."""
    if payload.get("format") != FORMAT:
        raise ValueError(
                f"unsupported bundle format {payload.get('format')!r}; "
                f"expected {FORMAT!r}"
        )
    groups: List[GroupPlan] = []
    for raw_group in payload["groups"]:
        width = int(raw_group["width"])
        dimension = int(raw_group["dimension"])
        rows = raw_group["base_columns"]
        if len(rows) != width:
            raise ValueError(
                    f"group {raw_group.get('name')!r}: base has {len(rows)} row(s), "
                    f"width is {width}"
            )
        for index, row in enumerate(rows):
            if len(row) != dimension:
                raise ValueError(
                        f"group {raw_group.get('name')!r}: base row {index} has "
                        f"{len(row)} slot(s), expected {dimension}"
                )
        base_columns = tuple(
                tuple(_decode_num(rows[row][col]) for row in range(width))
                for col in range(dimension)
        )
        layers: List[LayerPlan] = []
        for raw_layer in raw_group["layers"]:
            coefficients = tuple(
                    tuple(_decode_vector(row)) for row in raw_layer["coefficients"]
            )
            if len(coefficients) != dimension:
                raise ValueError(
                        f"layer {raw_layer['name']!r}: {len(coefficients)} coefficient "
                        f"row(s), expected {dimension} (one per slot)"
                )
            for index, row in enumerate(coefficients):
                if len(row) != int(raw_layer["input_dim"]):
                    raise ValueError(
                            f"layer {raw_layer['name']!r}: coefficient row {index} has "
                            f"{len(row)} entries, expected {raw_layer['input_dim']}"
                    )
            layers.append(
                    LayerPlan(
                            name=str(raw_layer["name"]),
                            group=str(raw_layer["group"]),
                            width=int(raw_layer["width"]),
                            input_dim=int(raw_layer["input_dim"]),
                            rank=int(raw_layer["rank"]),
                            slot_coefficients=coefficients,
                            adapter_ranks=tuple(int(v) for v in raw_layer["adapter_ranks"]),
                    )
            )
        if layers and layers[0].group != str(raw_group["name"]):
            raise ValueError("layer/group name mismatch in bundle")
        groups.append(
                GroupPlan(
                        name=str(raw_group["name"]),
                        width=width,
                        dimension=dimension,
                        slots=raw_group["slots"],
                        base_columns=base_columns,
                        layers=tuple(layers),
                )
        )
    return Bundle(groups=tuple(groups), format=FORMAT)


def bundle_to_json(bundle: Bundle) -> str:
    """Serialise to JSON text (canonical rationals, sorted-free key order)."""
    return json.dumps(
            bundle_to_dict(bundle), indent=2, sort_keys=True, ensure_ascii=False
    )


def bundle_from_json(text: str) -> Bundle:
    return bundle_from_dict(json.loads(text))
