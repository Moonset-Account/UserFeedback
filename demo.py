#!/usr/bin/env python3
"""Runnable demonstration of the adjacency synchronization lab.

Runs the scripted scenario required by the task: a neighbour drops and returns
during a generation-clear, and its old acknowledgements are delivered only
after the first advertisement of the next generation.

Usage:
    python3 demo.py
"""

from __future__ import annotations

import os
import sys

# Allow running directly from a source checkout without installation.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from adj_sync.scenario import run_stale_ack_demo  # noqa: E402


def main() -> int:
    report = run_stale_ack_demo()
    return 0 if report.all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
