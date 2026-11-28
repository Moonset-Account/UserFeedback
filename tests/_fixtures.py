"""Shared synthetic fixtures for the GROUPS window tests.

Everything here is generated locally; no network, no external files.
"""

from __future__ import annotations

from typing import Any, Dict, List


def row(partition: str, key: Any, row_id: int, value: Any) -> Dict[str, Any]:
    return {"partition": partition, "order_key": key, "row_id": row_id, "value": value}


def peer_across_three_batches() -> List[Dict[str, Any]]:
    """Sorted rows where one peer group spans three consecutive batches.

    Partition ``p1``: keys ``5`` (three rows), ``9`` (two rows), ``12`` (two
    rows).  Partition ``p2``: keys ``3`` (two rows) and ``5``.

    ``following_groups=2`` makes the first peer group's frame reach the
    partition tail of ``p1``; the last group of ``p2`` clamps at its tail.
    """
    return [
        row("p1", 5, 1, 2),
        row("p1", 5, 2, None),
        row("p1", 5, 3, 4),
        row("p1", 9, 4, 10),
        row("p1", 9, 5, -1),
        row("p1", 12, 6, None),
        row("p1", 12, 7, 5),
        row("p2", 3, 8, 7),
        row("p2", 3, 9, 1),
        row("p2", 5, 10, 3),
    ]


# The chunk-size cycle restarts at every partition boundary.  With this cycle
# p1 is cut into 1,1,1,1,2,1 rows and p2 restarts at 1.
ONE_ROW_THEN_PAIR_SIZES = [1, 1, 1, 1, 2, 1]


def mixed_partition_rows() -> List[Dict[str, Any]]:
    """Wider synthetic dataset with duplicates, negatives and NULLs."""
    rows: List[Dict[str, Any]] = []
    rid = 100
    keys = [1, 1, 2, 2, 2, 4, 7, 7, 9]
    values = [5, None, -3, 8, -3, 0, None, 2, 6]
    for key, value in zip(keys, values):
        rows.append(row("alpha", key, rid, value))
        rid += 1
    keys = [0, 0, 0, 3, 3, 8]
    values = [None, 4, 4, -7, 1, 9]
    for key, value in zip(keys, values):
        rows.append(row("beta", key, rid, value))
        rid += 1
    keys = [6, 6, 6, 6]
    values = [11, -2, 11, None]
    for key, value in zip(keys, values):
        rows.append(row("gamma", key, rid, value))
        rid += 1
    return rows
