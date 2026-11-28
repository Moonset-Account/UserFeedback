"""Shared fixtures for the test-suite: small synthetic scenarios only."""

from __future__ import annotations

from typing import Any, Sequence

from cabinet_planner import parse_scenario


def feeder(name: str, limits: dict[int, Any]) -> dict:
    return {"name": name, "limits": {str(k): v for k, v in limits.items()}}


def socket(name: str, feeder_name: str, phase: int) -> dict:
    return {"name": name, "feeder": feeder_name, "phase": phase}


def appliance(
    name: str,
    run: Any,
    surge: Any,
    start: tuple[str, str],
    target: tuple[str, str],
    allowed: Sequence[str] | None = None,
) -> dict:
    data = {
        "name": name,
        "power": {"run": run, "surge": surge},
        "start": {"main": start[0], "standby": start[1]},
        "target": {"main": target[0], "standby": target[1]},
    }
    if allowed is not None:
        data["allowed"] = list(allowed)
    return data


def scenario(feeders, sockets, appliances):
    return parse_scenario(
        {"feeders": feeders, "sockets": sockets, "appliances": appliances}
    )


#: Three feeders, two phases each (L0, L1); a common sandbox.
FEEDERS_3x2 = [feeder("A", {0: 10, 1: 10}), feeder("B", {0: 10, 1: 10}), feeder("C", {0: 10, 1: 10})]
SOCKETS_3x2 = [
    socket("A1", "A", 0),
    socket("A2", "A", 1),
    socket("B1", "B", 0),
    socket("B2", "B", 1),
    socket("C1", "C", 0),
    socket("C2", "C", 1),
]

#: Two feeders, one phase each; used to show the swap is impossible.
FEEDERS_2x1 = [feeder("A", {0: 10}), feeder("B", {0: 10})]
SOCKETS_2x1 = [socket("A1", "A", 0), socket("B1", "B", 0)]

#: Five appliances over three feeders.  Each appliance needs its own pair of
#: sockets for one wiring, so every feeder carries five sockets on phase 0 and
#: five on phase 1; the per-phase limit is set so the start is tight.
FEEDERS_5 = [
    feeder("A", {0: 20, 1: 12}),
    feeder("B", {0: 20, 1: 12}),
    feeder("C", {0: 20, 1: 12}),
]
SOCKETS_5 = [
    socket(f"{f}{i}", f, 0) for f in ("A", "B", "C") for i in range(1, 6)
] + [
    socket(f"{f}{i}p", f, 1) for f in ("A", "B", "C") for i in range(1, 6)
]
