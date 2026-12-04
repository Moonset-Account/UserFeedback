#!/usr/bin/env python3
"""Quick-start demonstration for the freqcompiler package.

Run from the workspace root with the standard library only::

    python3 examples/quickstart.py

It builds shared and private integer cumulative-frequency rows, exercises the
symbol->interval and reverse-lookup interfaces, and shows the
UnrepresentableError boundary.
"""

from __future__ import annotations

import os
import sys

# Allow running directly as ``python3 examples/quickstart.py`` from the
# workspace root without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from freqcompiler import UnrepresentableError, compile_frequency_tables  # noqa: E402


def main() -> None:
    vocab = ["<pad>", "the", "cat", "sat"]
    counts = {
        "ctx_a": {"the": 4, "cat": 2, "sat": 1},
        "ctx_b": {"the": 3, "sat": 2},
        "ctx_c": {"cat": 5},
    }

    # ctx_a and ctx_b share one table: their counts are merged before the
    # exact optimization.  <pad> is disabled and forced to zero.
    result = compile_frequency_tables(
        counts,
        vocab,
        total=32,
        disabled=["<pad>"],
        sharing=[["ctx_a", "ctx_b"]],
    )

    for row in result.rows:
        print(f"ROW table_id={row.table_id!r} members={row.context_ids}")
        print(f"  frequencies = {row.frequencies}")
        print(f"  cumulative  = {row.cumulative}")
        for interval in row.iter_intervals():
            print(
                f"  {interval.symbol!r:>8} -> "
                f"[{interval.start}, {interval.end})  (freq={interval.frequency})"
            )
        print(f"  reverse_table = {row.reverse_table()}")

    shared = result.row_for("ctx_a")
    print("lookup code 10 ->", shared.symbol_at(10))
    print("interval('the') ->", shared.interval("the"))
    print("ctx_b uses the same row:", result.row_for("ctx_b") is shared)

    try:
        # Three appeared tokens but only two integer cells of budget.
        compile_frequency_tables(
            {"x": {"the": 1, "cat": 1, "sat": 1}}, vocab, total=2
        )
    except UnrepresentableError as exc:
        print("UnrepresentableError:", exc)


if __name__ == "__main__":
    main()
