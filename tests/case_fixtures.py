"""Shared synthetic document builders for the unittest suite.

All data here is local, synthetic and hand-computable: no network, no real
equipment, no credentials.  The builders encode the exact rotation
convention used by the model (standard R(theta) on (re, im) columns).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from cabinet_capacity.phasors import rotation_matrix


def matrix_lists(angle_deg: float) -> list[list[float]]:
    m = rotation_matrix(math.radians(angle_deg))
    return [list(m[0]), list(m[1])]


def standard_rotation_doc(*, orders=(1, 3)) -> dict[str, Any]:
    """Explicit per-order matrices with A=0, B=-120*h, C=+120*h.

    Triplen orders (3, 9, ...) therefore map to identity on every phase.
    """
    angles = {"A": 0.0, "B": -120.0, "C": 120.0}
    matrices: dict[str, dict[str, list]] = {}
    for phase, base_angle in angles.items():
        matrices[phase] = {
            str(h): matrix_lists(base_angle * h) for h in orders
        }
    return matrices


def triplen_neutral_doc(*, neutral_limit: float = 9.0, phase_limit: float = 11.0,
                         carry_ratio: float = 1.0) -> dict[str, Any]:
    """Three identical phase loads whose h=3 components add in neutral.

    Six sockets: one A/B/C outlet on each of feeds F1 and F2.  Three devices
    are each qualified only on the same-phase F1/F2 pair, so a F1 loss leaves
    the full spectrum on the F2 socket of that device's phase.
    """
    sockets = [
        {"id": "a1", "phase": "A", "feed": "F1"},
        {"id": "a2", "phase": "A", "feed": "F2"},
        {"id": "b1", "phase": "B", "feed": "F1"},
        {"id": "b2", "phase": "B", "feed": "F2"},
        {"id": "c1", "phase": "C", "feed": "F1"},
        {"id": "c2", "phase": "C", "feed": "F2"},
    ]
    devices = []
    for dev_id, pair in (("DA", ["a1", "a2"]), ("DB", ["b1", "b2"]), ("DC", ["c1", "c2"])):
        devices.append({
            "id": dev_id,
            "carry_ratio": carry_ratio,
            "connectable_sockets": pair,
            "states": {"run": {"harmonics": {
                "1": {"mag": 10.0, "deg": 0.0},
                "3": {"mag": 3.0, "deg": 0.0},
            }}},
        })
    return {
        "title": "triplen-neutral-fixture",
        "phases": ["A", "B", "C"],
        "neutral": "N",
        "limits": {"A": phase_limit, "B": phase_limit, "C": phase_limit, "N": neutral_limit},
        "rotation_matrices": standard_rotation_doc(orders=(1, 3)),
        "sockets": sockets,
        "devices": devices,
        "scenarios": [
            {"id": "normal", "failed_feeds": []},
            {"id": "F1_lost", "failed_feeds": ["F1"]},
            {"id": "F2_lost", "failed_feeds": ["F2"]},
        ],
        "search": {"require_cross_feed": True},
    }


def two_device_boundary_doc(*, phase_limit: float = 12.0,
                            neutral_limit: float = 100.0) -> dict[str, Any]:
    """Two 12 A fundamental-only devices, one outlet per phase per feed."""
    sockets = [
        {"id": "a1", "phase": "A", "feed": "F1"},
        {"id": "b1", "phase": "B", "feed": "F1"},
        {"id": "c1", "phase": "C", "feed": "F1"},
        {"id": "a2", "phase": "A", "feed": "F2"},
        {"id": "b2", "phase": "B", "feed": "F2"},
        {"id": "c2", "phase": "C", "feed": "F2"},
    ]
    devices = [
        {"id": "P", "carry_ratio": 1.0, "connectable_sockets": ["a1", "b1", "c1", "a2", "b2", "c2"],
         "states": {"run": {"harmonics": {"1": {"mag": 12.0, "deg": 0.0}}}}},
        {"id": "Q", "carry_ratio": 1.0, "connectable_sockets": ["a1", "b1", "c1", "a2", "b2", "c2"],
         "states": {"run": {"harmonics": {"1": {"mag": 12.0, "deg": 0.0}}}}},
    ]
    return {
        "title": "two-device-boundary-fixture",
        "phases": ["A", "B", "C"],
        "neutral": "N",
        "limits": {"A": phase_limit, "B": phase_limit, "C": phase_limit, "N": neutral_limit},
        "rotation_matrices": standard_rotation_doc(orders=(1,)),
        "sockets": sockets,
        "devices": devices,
        "scenarios": [
            {"id": "normal", "failed_feeds": []},
            {"id": "F1_lost", "failed_feeds": ["F1"]},
            {"id": "F2_lost", "failed_feeds": ["F2"]},
        ],
        "search": {"require_cross_feed": True},
    }


def tiny_oracle_doc() -> dict[str, Any]:
    """Three varied devices over 8 sockets for the independent oracle check."""
    sockets = [
        {"id": "eA1", "phase": "A", "feed": "F1"},
        {"id": "eB1", "phase": "B", "feed": "F1"},
        {"id": "eC1", "phase": "C", "feed": "F1"},
        {"id": "eA2", "phase": "A", "feed": "F1"},
        {"id": "fA1", "phase": "A", "feed": "F2"},
        {"id": "fB1", "phase": "B", "feed": "F2"},
        {"id": "fC1", "phase": "C", "feed": "F2"},
        {"id": "fB2", "phase": "B", "feed": "F2"},
    ]
    all_ids = [s["id"] for s in sockets]
    device_specs = [
        ("T1", {1: (8.0, 0.0), 3: (1.2, 0.0)}),
        ("T2", {1: (7.0, -10.0), 5: (0.8, 20.0)}),
        ("T3", {1: (6.0, 20.0), 3: (0.9, -10.0), 5: (0.6, 0.0)}),
    ]
    devices = []
    for did, spec in device_specs:
        devices.append({
            "id": did,
            "carry_ratio": 1.0,
            "connectable_sockets": all_ids,
            "states": {"run": {"harmonics": {
                str(h): {"mag": mag, "deg": deg} for h, (mag, deg) in spec.items()
            }}},
        })
    return {
        "title": "tiny-oracle-fixture",
        "phases": ["A", "B", "C"],
        "neutral": "N",
        "limits": {"A": 14.0, "B": 14.0, "C": 14.0, "N": 20.0},
        "rotation_matrices": standard_rotation_doc(orders=(1, 3, 5)),
        "sockets": sockets,
        "devices": devices,
        "scenarios": [
            {"id": "normal", "failed_feeds": []},
            {"id": "F1_lost", "failed_feeds": ["F1"]},
            {"id": "F2_lost", "failed_feeds": ["F2"]},
        ],
        "search": {"require_cross_feed": True, "max_results": 3},
    }


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]
