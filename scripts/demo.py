"""End-to-end demonstration on locally fabricated data.

Run from the workspace root with:

    PYTHONPATH="$PWD" python3 -I scripts/demo.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from release_gate import Classification, compare_classifications  # noqa: E402

# Inline synthetic machine so the demo stays self-contained.
from release_gate import StateMachine  # noqa: E402


def build_machine() -> StateMachine:
    # s0 and s1 are both plausible initial states. q1 lands on non-terminal
    # states u0/u1 (hidden), so the first query cannot distinguish them. q2
    # then reveals branch-specific terminal results.
    return StateMachine(
        states={"s0", "s1", "u0", "u1", "tA", "tB"},
        initial_states={"s0", "s1"},
        query_labels={"q1", "q2"},
        internal_events=set(),
        transitions={
            ("s0", "q1"): ("u0",),
            ("s1", "q1"): ("u1",),
            ("u0", "q2"): ("tA",),
            ("u1", "q2"): ("tB",),
        },
        terminal_results={"tA": "A-ok", "tB": "B-ok"},
    )


def main() -> int:
    machine = build_machine()
    restricted = Classification("restricted", {"s0"})
    wider = Classification("wider", {"s0", "s1"})
    report = compare_classifications(machine, restricted, wider, ("q1", "q2"))
    print(report.format_text())
    print()
    print("JSON 视图:", report.to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
