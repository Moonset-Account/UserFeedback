"""Command line interface: evaluate an opening from a JSON calibration spec.

Usage::

    python3 -m seal_ruler evaluate --spec path/to/spec.json
    python3 -m seal_ruler demo

The spec accepts either tick records ``"ticks": [[px, true_lo, true_hi], ...]``
or separate ``"pixels"`` + ``"tick_intervals"`` / ``"cell_intervals"``.
See README.md for the full schema and the calibration scheme.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import CalibrationError
from .judge import evaluate_opening


def _spec_to_kwargs(spec: dict) -> dict:
    kwargs: dict = {
        "endpoints": tuple(spec["endpoints"]),
        "permitted_opening": float(spec["permitted_opening"]),
        "ratio_change_limit": spec.get("ratio_change_limit"),
        "change_mode": spec.get("change_mode", "absolute"),
        "tolerance": float(spec.get("tolerance", 1e-12)),
        "name": spec.get("name", "ruler-calibration"),
    }
    if spec.get("ticks") is not None:
        kwargs["tick_records"] = spec["ticks"]
    elif spec.get("tick_intervals") is not None:
        kwargs["pixels"] = spec["pixels"]
        kwargs["tick_intervals"] = spec["tick_intervals"]
    elif spec.get("cell_intervals") is not None:
        kwargs["pixels"] = spec["pixels"]
        kwargs["cell_intervals"] = spec["cell_intervals"]
    else:
        raise ValueError(
            "spec must contain one of: ticks, tick_intervals(+pixels), "
            "cell_intervals(+pixels)"
        )
    return kwargs


def demo_payload() -> dict:
    """Build a small synthetic showcase covering all required verdicts.

    Synthetic bent ruler: pixel cell widths decrease smoothly
    (50, 48, ..., 40 px) while nominal true cell lengths are 10 mm.
    Tick true-coordinate intervals are +/-0.2 mm around nominal positions;
    the adjacent ratio-change cap is 0.02 mm/px (the nominal chain changes
    by at most ~0.012 mm/px).  All numbers are local synthetic data.
    """
    pixels = [0.0, 50.0, 98.0, 144.0, 188.0, 230.0, 270.0]
    tick_intervals = [
        [0.0, 0.2],
        [9.8, 10.2],
        [19.8, 20.2],
        [29.8, 30.2],
        [39.8, 40.2],
        [49.8, 50.2],
        [59.8, 60.2],
    ]
    common = dict(
        pixels=pixels,
        tick_intervals=tick_intervals,
        ratio_change_limit=0.02,
        change_mode="absolute",
    )
    cases = [
        # Feasible gap ~[50.6, 51.3] mm; limit 53 -> always compliant.
        ("within-limit", (20.0, 250.0), 53.0),
        # Full span gap ~[59.6, 60.2] mm; limit 60 -> straddles.
        ("possible-exceed", (0.0, 270.0), 60.0),
        # Wide span gap ~[55.1, 55.7] mm; limit 54 -> always exceeds.
        ("certain-exceed", (10.0, 260.0), 54.0),
    ]
    out = []
    for label, ep, limit in cases:
        j = evaluate_opening(endpoints=ep, permitted_opening=limit, **common)
        d = j.to_dict()
        d["case"] = label
        out.append(d)
    # Incompatible calibration: tick intervals force a ratio jump of ~0.4
    # mm/px between adjacent cells while the cap allows only 0.01.
    bad = evaluate_opening(
        endpoints=(10.0, 180.0),
        permitted_opening=60.0,
        pixels=[0.0, 100.0, 200.0],
        tick_intervals=[[0.0, 0.1], [50.0, 50.2], [60.0, 60.2]],
        ratio_change_limit=0.01,
        change_mode="absolute",
    )
    bad_dict = bad.to_dict()
    bad_dict["case"] = "incompatible"
    out.append(bad_dict)
    return {"demo": True, "results": out}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m seal_ruler",
        description="Piecewise-linear bent-ruler seal opening judgment.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("evaluate", help="evaluate one JSON spec")
    ev.add_argument("--spec", default=None, help="path to JSON spec file")
    ev.add_argument("--json-string", default=None, help="inline JSON spec")
    sub.add_parser("demo", help="run built-in synthetic showcase")
    args = parser.parse_args(argv)

    try:
        if args.command == "demo":
            payload = demo_payload()
        else:
            if args.json_string is not None:
                spec = json.loads(args.json_string)
            elif args.spec is not None:
                spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
            else:
                raise ValueError("evaluate requires --spec PATH or --json-string JSON")
            judgment = evaluate_opening(**_spec_to_kwargs(spec))
            payload = judgment.to_dict()
    except (CalibrationError, ValueError, KeyError, TypeError,
            json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"},
                         ensure_ascii=False, indent=2))
        return 2

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
