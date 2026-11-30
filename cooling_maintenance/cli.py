"""Command-line replay of a cooling-maintenance order stored as JSON.

Usage:
    python3 -m cooling_maintenance ORDER.json [--json]

The JSON shape matches the public API::

    {
      "spin_up": 2,
      "units": [
        {"uid": "A", "capacity": {"r1": 6}, "cell_limit": 6,
         "ramp_percent": [50]}
      ],
      "regions": {"r1": ["A", "B"]},
      "cabinets": [
        {"cid": "c1", "region": "r1", "heat": [4, 5, 6, 4],
         "initial_margin": 2, "margin_capacity": 2}
      ],
      "switches": [{"unit": "A", "cell": 1}]
    }

``cell_limit``, ``ramp_percent`` and ``margin_capacity`` may be omitted to
take their documented defaults.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import ReplayResult, replay
from .models import (
    Cabinet,
    CoolingUnit,
    MaintenanceOrder,
    ReplayInputError,
    Switch,
)


def order_from_dict(data: dict[str, Any]) -> MaintenanceOrder:
    """Build a :class:`MaintenanceOrder` from a plain JSON-compatible dict."""
    if not isinstance(data, dict):
        raise ReplayInputError("order must be a JSON object")
    units = [
        CoolingUnit(
            uid=item["uid"],
            capacity=item["capacity"],
            cell_limit=item.get("cell_limit"),
            ramp_percent=item.get("ramp_percent"),
        )
        for item in data.get("units", [])
    ]
    cabinets = [
        Cabinet(
            cid=item["cid"],
            region=item["region"],
            heat=item["heat"],
            initial_margin=item["initial_margin"],
            margin_capacity=item.get("margin_capacity"),
        )
        for item in data.get("cabinets", [])
    ]
    switches = [
        Switch(unit=item["unit"], cell=item["cell"])
        for item in data.get("switches", [])
    ]
    return MaintenanceOrder(
        units=units,
        regions=data.get("regions", {}),
        cabinets=cabinets,
        switches=switches,
        spin_up=data.get("spin_up", 2),
    )


def result_to_dict(result: ReplayResult) -> dict[str, Any]:
    payload: dict[str, Any] = {"feasible": result.feasible}
    if result.failure is not None:
        payload["failure"] = {
            "cell": result.failure.cell,
            "region": result.failure.region,
            "cabinet": result.failure.cabinet,
            "reason": result.failure.reason,
        }
    payload["cells"] = [
        {
            "cell": cell.cell,
            "percent": cell.percent,
            "unit_to_region": [
                {"unit": uid, "region": region, "cooling": qty}
                for (uid, region), qty in sorted(cell.unit_to_region.items())
            ],
            "cabinet_cooling": cell.cabinet,
            "margin_after": cell.margin_after,
        }
        for cell in result.cells
    ]
    payload["min_margin"] = result.min_margin
    payload["min_margin_at"] = list(result.min_margin_at) if result.min_margin_at else None
    return payload


def render_text(result: ReplayResult) -> str:
    lines: list[str] = []
    if result.feasible:
        lines.append("feasible: yes")
    else:
        lines.append("feasible: no")
        lines.append("first failure: " + result.describe_failure())
    for cell in result.cells:
        units = ", ".join(
            f"{uid}->{region}:{qty}"
            for (uid, region), qty in sorted(cell.unit_to_region.items())
        )
        cabs = ", ".join(f"{cid}:{qty}" for cid, qty in sorted(cell.cabinet.items()))
        margins = ", ".join(
            f"{cid}:{qty}" for cid, qty in sorted(cell.margin_after.items())
        )
        percents = ", ".join(f"{uid}:{pct}%" for uid, pct in sorted(cell.percent.items()))
        lines.append(
            f"cell {cell.cell}: [{percents}] | allocation {units or '-'} | "
            f"cabinets {cabs or '-'} | margin after {margins or '-'}"
        )
    if result.feasible:
        cid, cell_no = result.min_margin_at  # type: ignore[misc]
        lines.append(f"min margin: {result.min_margin} at cabinet {cid} after cell {cell_no}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m cooling_maintenance",
        description="Replay a cooling-maintenance order offline.",
    )
    parser.add_argument("order", type=Path, help="path to the order JSON file")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)

    try:
        data = json.loads(args.order.read_text(encoding="utf-8"))
        order = order_from_dict(data)
        result = replay(order)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read order: {exc}", file=sys.stderr)
        return 2
    except ReplayInputError as exc:
        print(f"error: invalid order: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result_to_dict(result), indent=2, sort_keys=True))
    else:
        print(render_text(result))
    return 0 if result.feasible else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
