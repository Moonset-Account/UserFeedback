"""Worked example: a peer group spanning three batches, lookahead at the tail.

Run ``python3 -I examples/three_batch_example.py`` (add the repository root to
``sys.path`` first, see the script).  The script prints, for every row, the
group index, frame membership and the three aggregates, then checks them
against the whole-partition reference and repeats the run across a JSON
checkpoint.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from window_groups import (  # noqa: E402  (path bootstrap above)
    GroupFrameSpec,
    GroupsWindowOperator,
    compare_outputs,
    digest_outputs,
    iter_sorted_chunks,
    reference_window,
)


def build_rows():
    """p1: {5:[1,2,3]}, {9:[4,5]}, {12:[6,7]}; p2: {3:[8,9]}, {5:[10]}."""
    return [
        {"partition": "p1", "order_key": 5, "row_id": 1, "value": 2},
        {"partition": "p1", "order_key": 5, "row_id": 2, "value": None},
        {"partition": "p1", "order_key": 5, "row_id": 3, "value": 4},
        {"partition": "p1", "order_key": 9, "row_id": 4, "value": 10},
        {"partition": "p1", "order_key": 9, "row_id": 5, "value": -1},
        {"partition": "p1", "order_key": 12, "row_id": 6, "value": None},
        {"partition": "p1", "order_key": 12, "row_id": 7, "value": 5},
        {"partition": "p2", "order_key": 3, "row_id": 8, "value": 7},
        {"partition": "p2", "order_key": 3, "row_id": 9, "value": 1},
        {"partition": "p2", "order_key": 5, "row_id": 10, "value": 3},
    ]


def main() -> int:
    rows = build_rows()
    sizes = [1, 1, 1, 1, 2, 1]
    batches = list(iter_sorted_chunks(rows, sizes))
    spec = GroupFrameSpec(preceding_groups=0, following_groups=2,
                          aggregates=("sum", "count", "min"))

    print("batches (one partition per batch):")
    for index, batch in enumerate(batches):
        print("  batch %d  partition=%s  rows=%s" %
              (index, batch["partition"],
               [(r["order_key"], r["row_id"]) for r in batch["rows"]]))

    print()
    print("running operator (batch sizes %r, following_groups=2):" % (sizes,))
    op = GroupsWindowOperator(spec)
    outputs = []
    for index, batch in enumerate(batches):
        produced = op.push_batch(batch)
        print("  after batch %d: %2d row(s) published" % (index, len(produced)))
        outputs.extend(produced)
    outputs.extend(op.finish())

    print()
    header = "row  key  grp  frame rows                 sum  count  min"
    print(header)
    print("-" * len(header))
    for output in outputs:
        frame = ",".join(str(rid) for _group, rid in output.frame)
        agg = output.aggregates
        print("%3d  %3s  %3d  %-24s %4s  %5d  %4s" %
              (output.row_id, output.order_key, output.group_index, frame,
               agg["sum"], agg["count"], agg["min"]))

    expected = reference_window(spec, rows)
    problems = compare_outputs(outputs, expected)
    print()
    print("matches whole-partition reference:", "yes" if not problems else problems)

    # Show that the tail-lookahead rows are published exactly at the switch.
    p1_tail = [o for o in outputs if o.partition == "p1"]
    print("every p1 row (incl. tail lookahead) was published exactly once:",
          [o.row_id for o in p1_tail] == [1, 2, 3, 4, 5, 6, 7])
    print("row 1's frame ends at the p1 tail, never reaching p2:",
          all(partition == "p1" for _g, rid in outputs[0].frame
              for partition in [next(r["partition"] for r in rows if r["row_id"] == rid)]))

    # Checkpoint half-way (inside the key-5 peer group) and replay.
    op = GroupsWindowOperator(spec)
    first = []
    for batch in batches[:2]:
        first.extend(op.push_batch(batch))
    payload = op.checkpoint()
    text = json.dumps(payload, sort_keys=True)
    restored = GroupsWindowOperator.restore(json.loads(text))
    second = []
    for batch in batches[2:]:
        second.extend(restored.push_batch(batch))
    second.extend(restored.finish())
    replayed = first + second
    print("checkpoint after batch 1: %d row(s) published, %d pending, %d bytes" %
          (len(first), len(payload["pending"]), len(text)))
    print("replay matches reference:",
          "yes" if not compare_outputs(replayed, expected) else "NO")
    print("replay digest:", digest_outputs(replayed))
    print("operator digest:", restored.published_boundary["digest"])
    print("digests agree:", digest_outputs(replayed) ==
          restored.published_boundary["digest"])

    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
