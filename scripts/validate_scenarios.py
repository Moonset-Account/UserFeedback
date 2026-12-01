#!/usr/bin/env python3
"""Run deterministic local synthetic scenarios and print validation evidence.

This script is not a substitute for tests/test_*.py; it is a small smoke
and acceptance harness for the scenarios called out in the task:

* exact unit conversion in a normal thread-pool/backlog/queue-time release;
* switch combinations interleaved with conditional equations/ranges;
* minimal unsatisfiable constraint cores;
* two-distinct-value witnesses;
* internal degrees of freedom with a unique public sum.
"""

from __future__ import annotations

import json
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config_preflight import preflight  # noqa: E402
from config_preflight.units import UnitRegistry  # noqa: E402


def load_example(name: str) -> dict:
    return json.loads((ROOT / "examples" / name).read_text(encoding="utf-8"))


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def main() -> int:
    registry = UnitRegistry()
    check(registry.convert("1500", "ms", "s") == Fraction(3, 2), "1500 ms converts exactly to 3/2 s")
    check(registry.convert("1", "min", "ms") == 60_000, "1 minute converts exactly to 60000 ms")

    normal = preflight(load_example("normal_release.json"))
    check(normal.approved, "normal joint parameter release is approved")
    check(normal.combination_status_counts == {"unique": 2, "infeasible": 0, "multiple": 0}, "normal switch combinations are unique")
    normal_combo = normal.combinations[0]
    check(normal_combo.values["pool_size"] == Fraction(64), "absolute pool setting evaluates to 64")
    check(normal_combo.values["backlog_capacity"] == Fraction(101), "rational backlog definition evaluates to 3/2*64+5=101")
    check(normal_combo.values["queue_delay"] == Fraction(3, 2), "1500 ms queue delay is canonical 3/2 s")
    queue_seconds = normal.services["queue-service-seconds"].evaluations[0]["parameters"]["queue_delay"]
    check(queue_seconds["read_value"] == "3/2", "service reading queue delay in seconds receives exact 3/2")
    queue_ms = normal.services["queue-service-millis"].evaluations[0]["parameters"]["queue_delay"]
    check(queue_ms["read_value"] == "1500", "service reading queue delay in milliseconds receives 1500")

    internal = preflight(load_example("internal_sum.json"))
    check(internal.approved, "unique public sum releases despite internal freedom")
    internal_combo = internal.combinations[0]
    check(internal_combo.status == "multiple", "complete internal system is classified multiple")
    check(internal_combo.parameter_status["public_sum"] == "unique", "public_sum projection is unique")
    check(internal_combo.values["public_sum"] == Fraction(120), "public sum equals exactly 120")
    witness = internal_combo.witnesses["internal_a"]
    check(
        witness["first_assignment"]["public_sum"] == "120"
        and witness["second_assignment"]["public_sum"] == "120",
        "both internal witnesses keep the public sum at 120",
    )
    check(
        witness["first_assignment"]["internal_a"] != witness["second_assignment"]["internal_a"],
        "internal witness assignments are genuinely different",
    )

    switches = preflight(load_example("switch_interleaving.json"))
    check(
        [c.status for c in switches.combinations] == ["multiple", "unique", "infeasible", "infeasible"],
        "four switch combinations are classified in enumeration order",
    )
    infeasible_combo = switches.combinations[2]
    core_ids = {item["id"] for item in infeasible_combo.unsat_core}
    check(core_ids == {"base-x-one", "override-x-two-if-a"}, f"minimal unsat core is {sorted(core_ids)}")
    check(switches.services["strict-ab-reader"].ok, "service reachable only at the unique interleaving combo is approved")
    check(not switches.services["x-reader-all-combinations"].ok, "service reaching infeasible combos is blocked")

    witness_spec = {
        "version": "script-witness",
        "parameters": {"x": "count", "y": "count"},
        "equations": [{"id": "sum-ten", "coeffs": {"x": 1, "y": 1}, "rhs": {"value": 10, "unit": "count"}}],
        "ranges": [
            {"id": "x-range", "parameter": "x", "min": 0, "max": 10},
            {"id": "y-range", "parameter": "y", "min": 0, "max": 10},
        ],
        "services": {"x-reader": {"reads": {"x": "count"}}},
    }
    witness_report = preflight(witness_spec)
    blocker = witness_report.services["x-reader"].blockers[0]
    witness_data = blocker["witness"]
    check(
        Fraction(witness_data["first_parameter_value"]) != Fraction(witness_data["second_parameter_value"]),
        "blocked read parameter has two distinct witness values",
    )
    check(
        Fraction(witness_data["first_assignment"]["x"]) + Fraction(witness_data["first_assignment"]["y"]) == 10
        and Fraction(witness_data["second_assignment"]["x"]) + Fraction(witness_data["second_assignment"]["y"]) == 10,
        "both witness assignments satisfy x+y=10",
    )

    print("\nALL LOCAL SCENARIO CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
