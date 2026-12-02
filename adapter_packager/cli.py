"""Command-line entry point for the offline packager.

Usage::

    python3 -m adapter_packager pack spec.json --out bundle.json
    python3 -m adapter_packager check spec.json
    python3 -m adapter_packager serve bundle.json --layer L1 --inputs inputs.json

``spec.json`` describes layers, their adapters and any shared-group
declarations (see README).  Exit codes: 0 success, 2 invalid input, 3 slot
shortfall (the diagnosis is printed to stderr).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List

from .codec import bundle_from_json, bundle_to_json
from .model import Adapter, LayerSpec
from .pack import InsufficientSlots, PackingError, SharedGroup, pack
from .runtime import load_bundle


def _adapter_from_dict(raw: Dict[str, Any], layer_name: str, index: int) -> Adapter:
    for key in ("a", "b"):
        if key not in raw:
            raise ValueError(f"layer {layer_name!r} adapter {index}: missing {key!r}")
    return Adapter(
            a=raw["a"],
            b=raw["b"],
            coefficient=raw.get("coefficient", 1),
            transpose=raw.get("transpose", "none"),
            label=str(raw.get("label", f"{layer_name}.adapter{index}")),
    )


def spec_to_layers(spec: Dict[str, Any]) -> List[LayerSpec]:
    if "layers" not in spec or not spec["layers"]:
        raise ValueError("spec must contain a non-empty 'layers' list")
    layers = []
    for raw_layer in spec["layers"]:
        name = raw_layer.get("name")
        if not name:
            raise ValueError("every layer needs a name")
        adapters = [
                _adapter_from_dict(raw, name, index)
                for index, raw in enumerate(raw_layer.get("adapters", []))
        ]
        if not adapters:
            raise ValueError(f"layer {name!r} has no adapters")
        layers.append(
                LayerSpec(
                        name=name,
                        adapters=adapters,
                        slot_budget=raw_layer.get("slot_budget"),
                )
        )
    return layers


def spec_to_groups(spec: Dict[str, Any]):
    raw_groups = spec.get("groups")
    if not raw_groups:
        return None
    groups = []
    for raw in raw_groups:
        if "name" not in raw or "layers" not in raw:
            raise ValueError("every group needs 'name' and 'layers'")
        groups.append(
                SharedGroup(
                        name=raw["name"],
                        layers=raw["layers"],
                        slots=raw.get("slots"),
                )
        )
    return groups


def build_bundle(spec: Dict[str, Any]):
    return pack(
            spec_to_layers(spec),
            groups=spec_to_groups(spec),
            slots=spec.get("slots"),
    )


def _cmd_pack(args: argparse.Namespace) -> int:
    with open(args.spec, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    try:
        bundle = build_bundle(spec)
    except InsufficientSlots as exc:
        print(f"slot shortfall: {exc.diagnosis.describe()}", file=sys.stderr)
        for column in exc.diagnosis.unfit_columns:
            print(
                    f"  unfit: {column.describe()} vector={_vector_text(column.vector)}",
                    file=sys.stderr,
            )
        return 3
    except (PackingError, ValueError, TypeError) as exc:
        print(f"invalid spec: {exc}", file=sys.stderr)
        return 2
    text = bundle_to_json(bundle)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    else:
        print(text)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    with open(args.spec, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    try:
        bundle = build_bundle(spec)
    except InsufficientSlots as exc:
        print(exc.diagnosis.describe(), file=sys.stderr)
        return 3
    except (PackingError, ValueError, TypeError) as exc:
        print(f"invalid spec: {exc}", file=sys.stderr)
        return 2
    loaded = load_bundle(bundle)
    print(
            f"ok: {len(bundle.groups)} group(s), {bundle.total_slots} slot(s), "
            f"layers {list(loaded.layer_names)}"
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    with open(args.bundle, "r", encoding="utf-8") as handle:
        bundle = bundle_from_json(handle.read())
    with open(args.inputs, "r", encoding="utf-8") as handle:
        inputs = json.load(handle)
    loaded = load_bundle(bundle)
    output = loaded.serve(args.layer, inputs)
    result = [
            [_text(v) for v in row] for row in output.output
    ]
    print(json.dumps({"layer": output.layer, "output": result}, indent=2))
    return 0


def _vector_text(vector) -> str:
    return "[" + ", ".join(_text(v) for v in vector) + "]"


def _text(value) -> str:
    from .rational import Rational

    return Rational(value).to_json()


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
            prog="adapter_packager",
            description="Offline deployment packager for shared-base adapters",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pack = sub.add_parser("pack", help="pack a spec into a deployment bundle")
    p_pack.add_argument("spec")
    p_pack.add_argument("--out", default=None)
    p_pack.set_defaults(handler=_cmd_pack)

    p_check = sub.add_parser("check", help="validate a spec and report dimensions")
    p_check.add_argument("spec")
    p_check.set_defaults(handler=_cmd_check)

    p_serve = sub.add_parser("serve", help="serve a layer from a packed bundle")
    p_serve.add_argument("bundle")
    p_serve.add_argument("--layer", required=True)
    p_serve.add_argument("--inputs", required=True)
    p_serve.set_defaults(handler=_cmd_serve)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
