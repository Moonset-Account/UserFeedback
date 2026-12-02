#!/usr/bin/env python3
"""End-to-end synthetic demonstration for varrestore.

Loads ``tests/fixtures/debug_session.json`` (a fully local synthetic paused
debugger session) and prints what the restoration library can read at several
instruction addresses and inline call instances.

Run from the repository root::

    python3 examples/demo_debug_session.py

No network access or third-party dependencies are required.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from varrestore import Restorer, load_scenario  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "debug_session.json"

QUERIES = [
    # (label, variable, pc, inline_path)
    ("boundary before 0x401060 (half-open)", "counter", 0x40105F, ()),
    ("exactly at 0x401060 -> next interval", "counter", 0x401060, ()),
    ("128-bit var across rax + stack slot", "big", 0x401020, ()),
    ("96-bit var across r8 + stack slot", "wide96", 0x401020, ()),
    ("outer-layer same-name x", "x", 0x401020, ()),
    ("inline-layer same-name x (bit slice)", "x", 0x401090, ("inner@0x401080",)),
    ("inline pair: register slice + stack slice", "pair", 0x401090,
     ("inner@0x401080",)),
    ("nested-inline z constant", "z", 0x4010A5,
     ("inner@0x401080", "inner2@0x4010A0")),
    ("gapped 64-bit stack slot", "gapped", 0x401020, ()),
    ("contradictory two-source bit", "conf", 0x401020, ()),
    ("agreeing overlapping sources", "agree", 0x401020, ()),
]


def main() -> int:
    table, snapshot = load_scenario(FIXTURE)
    restorer = Restorer(table, snapshot)
    print(f"Loaded synthetic scenario: {FIXTURE.name}")
    print(f"Endianness: {snapshot.endianness.value}; "
          f"registers: {len(snapshot.registers.names())}; "
          f"present memory bytes: {len(snapshot.memory)}")
    print("=" * 78)
    for label, name, pc, path in QUERIES:
        result = restorer.restore(name, pc, path)
        path_text = "/".join(path) if path else "<root>"
        print(f"\n[{label}]")
        print(f"  variable={name} width={result.width} pc=0x{pc:x} "
              f"inline={path_text}")
        print(f"  value      = 0x{result.value:X}")
        print(f"  known_mask= 0x{result.known_mask:X} "
              f"({result.known_mask.bit_count()} authoritative bits)")
        if result.unknown_mask:
            print(f"  unknown   = 0x{result.unknown_mask:X} "
                  f"({result.unknown_mask.bit_count()} hole bits)")
        if result.conflicts:
            print(f"  CONFLICTS = {len(result.conflicts)} bit(s) with both sources:")
            for conflict in result.conflicts:
                sides = " | ".join(
                    f"bit={opt.value} <- {opt.source.kind}#{opt.source.piece_index} "
                    f"({opt.source.detail})"
                    for opt in conflict.options
                )
                print(f"    bit {conflict.bit}: {sides}")
        if result.warnings:
            for warning in result.warnings:
                print(f"  warning: {warning}")
    print("\n" + "=" * 78)
    print("Done. Machine-readable output is available via VariableResult.to_dict().")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
