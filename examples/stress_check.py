"""Extended randomised verification (not part of the unittest suite).

Runs 500 fixed seeds of random partitions / peer groups / batch sizes /
offsets / exclusions, comparing the batched operator to the whole-partition
reference both uninterrupted and with a checkpoint-restore-replay at *every*
batch boundary.  Prints the failure count and exits non-zero if any.

    python3 -I examples/stress_check.py
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from window_groups import (  # noqa: E402
    EXCLUSIONS,
    GroupFrameSpec,
    GroupsWindowOperator,
    compare_outputs,
    iter_sorted_chunks,
    reference_window,
)
from test_randomized import make_rows, make_sizes  # noqa: E402


def main() -> int:
    failures = 0
    cases = 0
    for seed in range(500):
        rng = random.Random(seed * 7919)
        rows = make_rows(rng)
        sizes = make_sizes(rng)
        spec = GroupFrameSpec(
            preceding_groups=rng.randint(0, 4),
            following_groups=rng.randint(0, 4),
            exclusion=rng.choice(EXCLUSIONS),
        )
        batches = list(iter_sorted_chunks(rows, sizes))
        expected = reference_window(spec, rows)

        op = GroupsWindowOperator(spec)
        actual = []
        for batch in batches:
            actual.extend(op.push_batch(batch))
        actual.extend(op.finish())
        cases += 1
        problems = compare_outputs(actual, expected)
        if problems:
            failures += 1
            print("uninterrupted failure seed=%d sizes=%r spec=%r: %s"
                  % (seed, sizes, spec, problems[:2]))
            continue

        for cut in range(len(batches) + 1):
            op = GroupsWindowOperator(spec)
            before = []
            for batch in batches[:cut]:
                before.extend(op.push_batch(batch))
            restored = GroupsWindowOperator.restore(json.loads(op.checkpoint_json()))
            after = []
            for batch in batches[cut:]:
                after.extend(restored.push_batch(batch))
            after.extend(restored.finish())
            cases += 1
            if compare_outputs(before + after, expected):
                failures += 1
                print("replay failure seed=%d cut=%d sizes=%r spec=%r"
                      % (seed, cut, sizes, spec))
                break
    print("cases: %d, failures: %d" % (cases, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
