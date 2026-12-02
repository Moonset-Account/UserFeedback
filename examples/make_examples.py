#!/usr/bin/env python3
"""Generate local synthetic JSON task examples for the bootstrap verifier.

Run from the repository root:

    python3 examples/make_examples.py

The generated files are self-contained local fixtures; they do not contact any
network service.
"""

from __future__ import annotations

import json
from pathlib import Path

OUTPUT_DIR = Path(__file__).resolve().parent


def envelope(payload: str, *, generated_at: str, route: str, tick: int | None = None) -> str:
    document: dict[str, object] = {"payload": payload}
    if tick is not None:
        document["tick"] = tick
    document["generated_at"] = generated_at
    document["route"] = route
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def write_task(name: str, task: dict[str, object]) -> Path:
    path = OUTPUT_DIR / name
    path.write_text(json.dumps(task, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def make_polymorphic_pass() -> Path:
    raw_a = envelope("same-public-artifact", generated_at="2026-01-01T00:00:00Z", route="left")
    raw_b = envelope("same-public-artifact", generated_at="2026-01-02T00:00:00Z", route="right")
    task = {
        "task_id": "example-polymorphic-public-cycle",
        "release_policy": {
            "targets": ["pkg"],
            "normalizers": {
                "pkg": {
                    "type": "json_strip_fields",
                    "fields": ["generated_at", "route"],
                }
            },
        },
        "graph": {
            "stages": [
                {
                    "id": "rotate-metadata",
                    "produces": "pkg",
                    "requires": ["pkg"],
                    "table": [
                        {"when": [raw_a], "output": raw_b},
                        {"when": [raw_b], "output": raw_a},
                    ],
                }
            ]
        },
        "seeds": [
            {"id": "seed-from-source-a", "artifacts": {"pkg": raw_a}},
            {"id": "seed-from-source-b", "artifacts": {"pkg": raw_b}},
        ],
    }
    return write_task("polymorphic_pass.json", task)


def make_temporary_divergence() -> Path:
    a0 = envelope("shared", generated_at="2026-01-01T00:00:00Z", route="alpha", tick=0)
    a1 = envelope("shared", generated_at="2026-01-01T01:00:00Z", route="alpha", tick=1)
    a2 = envelope("branch-alpha", generated_at="2026-01-01T02:00:00Z", route="alpha", tick=2)

    b0 = envelope("shared", generated_at="2026-02-01T00:00:00Z", route="beta", tick=0)
    b1 = envelope("shared", generated_at="2026-02-01T01:00:00Z", route="beta", tick=1)
    b2 = envelope("branch-beta", generated_at="2026-02-01T02:00:00Z", route="beta", tick=2)

    task = {
        "task_id": "example-temporary-equality-then-divergence",
        "release_policy": {
            "targets": ["pkg"],
            "normalizers": {
                "pkg": {
                    "type": "json_strip_fields",
                    "fields": ["tick", "route", "generated_at"],
                }
            },
        },
        "graph": {
            "stages": [
                {
                    "id": "advance",
                    "produces": "pkg",
                    "requires": ["pkg"],
                    "table": [
                        {"when": [a0], "output": a1},
                        {"when": [a1], "output": a2},
                        {"when": [a2], "output": a2},
                        {"when": [b0], "output": b1},
                        {"when": [b1], "output": b2},
                        {"when": [b2], "output": b2},
                    ],
                }
            ]
        },
        "seeds": [
            {"id": "source-alpha", "artifacts": {"pkg": a0}},
            {"id": "source-beta", "artifacts": {"pkg": b0}},
        ],
    }
    return write_task("temporary_divergence.json", task)


def main() -> None:
    for path in (make_polymorphic_pass(), make_temporary_divergence()):
        print(path)


if __name__ == "__main__":
    main()
