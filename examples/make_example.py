#!/usr/bin/env python3
"""Generate the offline synthetic cabinet input used by the demo and tests.

The document is fully synthetic and local: two feed groups (F1/F2),
12 sockets (two outlets per phase per feed), five dual-power servers with
idle/peak states and explicit per-order rotation matrices.

Run from the workspace root:  python3 examples/make_example.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cabinet_capacity.phasors import standard_order_matrices  # noqa: E402

ORDERS = [1, 3, 5, 9]
PHASE_ANGLES = {"A": 0.0, "B": -120.0, "C": 120.0}

# Explicit input-given rotation matrices, generated with the standard
# phase-sequence rule R(h * theta_phase).  In particular h=3 and h=9 map to
# identity on every phase (triplen/zero-sequence components add in neutral).
ROTATIONS = standard_order_matrices(PHASE_ANGLES, ORDERS, multiply_by_order=True)


def ph(mag: float, deg: float = 0.0) -> dict:
    return {"mag": mag, "deg": deg}


def harmonics(spec: dict[int, tuple[float, float]]) -> dict[str, dict]:
    return {str(order): ph(mag, deg) for order, (mag, deg) in sorted(spec.items())}


def socket(sid: str, phase: str, feed: str) -> dict:
    return {"id": sid, "phase": phase, "feed": feed,
            "label": f"{feed} outlet {sid} on phase {phase}"}


SOCKETS = [
    socket("SA1", "A", "F1"), socket("SA2", "A", "F1"),
    socket("SB1", "B", "F1"), socket("SB2", "B", "F1"),
    socket("SC1", "C", "F1"), socket("SC2", "C", "F1"),
    socket("TA1", "A", "F2"), socket("TA2", "A", "F2"),
    socket("TB1", "B", "F2"), socket("TB2", "B", "F2"),
    socket("TC1", "C", "F2"), socket("TC2", "C", "F2"),
]

# Each device may use three F1 outlets and three F2 outlets spanning A/B/C.
CONNECTABLE = {
    "D1": ["SA1", "SB1", "SC1", "TA1", "TB1", "TC1"],
    "D2": ["SA2", "SB2", "SC2", "TA2", "TB2", "TC2"],
    "D3": ["SA1", "SB2", "SC1", "TA2", "TB1", "TC2"],
    "D4": ["SA2", "SB1", "SC2", "TA1", "TB2", "TC1"],
    # D5 is a smaller unit qualified only on phases A/B outlets.
    "D5": ["SA1", "SA2", "SB1", "SB2", "TA1", "TA2", "TB1", "TB2"],
}

# Peak-state spectra in the reference (phase-A) frame.  Angles are degrees.
PEAK = {
    "D1": {1: (9.0, 0.0), 3: (1.7, 0.0), 5: (0.9, -10.0), 9: (0.55, 0.0)},
    "D2": {1: (8.0, -5.0), 3: (1.5, 12.0), 5: (0.75, 20.0), 9: (0.45, 0.0)},
    "D3": {1: (7.0, 5.0), 3: (1.3, -15.0), 5: (0.65, 0.0), 9: (0.40, 30.0)},
    "D4": {1: (6.0, 0.0), 3: (1.1, 0.0), 5: (0.55, -20.0), 9: (0.30, 0.0)},
    "D5": {1: (4.5, 0.0), 3: (0.9, 0.0), 5: (0.45, 0.0), 9: (0.20, 0.0)},
}
IDLE_SCALE = 0.35


def build_document() -> dict:
    devices = []
    for did in ("D1", "D2", "D3", "D4", "D5"):
        peak = PEAK[did]
        idle = {h: (mag * IDLE_SCALE, deg) for h, (mag, deg) in peak.items()}
        devices.append({
            "id": did,
            "description": f"Synthetic dual-power server {did}",
            "carry_ratio": 1.0,
            "normal_share_each": 0.5,
            "connectable_sockets": CONNECTABLE[did],
            "states": {
                "peak": {
                    "description": "Full compute load",
                    "harmonics": harmonics(peak),
                },
                "idle": {
                    "description": "Idle/background load",
                    "harmonics": harmonics(idle),
                },
            },
        })

    return {
        "version": 1,
        "title": "small-cabinet-synthetic-01",
        "description": (
            "Fully synthetic small cabinet: two feed groups F1/F2, three phases "
            "A/B/C plus neutral N, five dual-power servers with idle/peak states, "
            "explicit per-order rotation matrices and three listed combinations "
            "(normal, F1 lost, F2 lost)."
        ),
        "phases": ["A", "B", "C"],
        "neutral": "N",
        "limits": {"A": 25.0, "B": 25.0, "C": 25.0, "N": 6.0},
        "rotation_matrices": {
            phase: {str(order): matrix for order, matrix in tables.items()}
            for phase, tables in ROTATIONS.items()
        },
        "redundancy": {"require_cross_feed": True},
        "default_carry_ratio": 1.0,
        "default_normal_share_each": 0.5,
        "sockets": SOCKETS,
        "devices": devices,
        "scenarios": [
            {"id": "normal", "failed_feeds": [], "description": "Both feeds healthy"},
            {"id": "feed_F1_lost", "failed_feeds": ["F1"],
             "description": "Feed F1 (PDU-1) lost; surviving F2 input carries the load"},
            {"id": "feed_F2_lost", "failed_feeds": ["F2"],
             "description": "Feed F2 (PDU-2) lost; surviving F1 input carries the load"},
        ],
        "search": {
            "state": None,
            "max_results": 5,
            "node_limit": 2_000_000,
            "optimal_count_cap": 100_000,
        },
    }


def main() -> None:
    out = ROOT / "examples" / "synthetic_cabinet.json"
    out.write_text(json.dumps(build_document(), ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(f"Wrote {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
