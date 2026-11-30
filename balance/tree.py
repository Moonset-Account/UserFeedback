"""Iterative segment tree over one partition.

The tree stores only :class:`~balance.operator.Summary` objects: leaves hold
single-record summaries, internal nodes hold the concatenation of their
children.  A point update recomputes just the leaf-to-root path
(``O(log n)`` merges) instead of rescanning the partition, and
:meth:`PartitionTree.update` reports exactly which tree nodes were recomputed.
"""

from typing import Any, List, Mapping, Optional, Sequence

from .operator import (
    Summary,
    concat,
    evaluate,
    identity,
    leaf_summary,
    preimage,
)
from .interval import IntegerInterval


class PartitionTree:
    """Segment tree supporting point updates, range queries and reverse lookup."""

    def __init__(self, rows: Optional[Sequence[Mapping[str, Any]]] = None):
        rows = list(rows) if rows is not None else []
        self._n = len(rows)
        size = 1
        while size < self._n:
            size <<= 1
        self._size = size

        unit = identity()
        # _tree[size + i] is the leaf of record i; padding leaves stay identity.
        self._tree: List[Summary] = [unit] * (2 * size)
        for i, row in enumerate(rows):
            self._tree[size + i] = leaf_summary(row)
        for node in range(size - 1, 0, -1):
            self._tree[node] = concat(
                self._tree[node << 1], self._tree[node << 1 | 1]
            )

        # Statistics: every merge performed while serving updates/queries.
        # Build-time merges are construction, not recomputation, so excluded.
        self._merge_count = 0

    # ------------------------------------------------------------------
    @property
    def size(self) -> int:
        """Number of records in the partition."""

        return self._n

    @property
    def capacity(self) -> int:
        """Padded, power-of-two number of leaf slots."""

        return self._size

    @property
    def merge_count(self) -> int:
        """How many summary merges happened since the last :meth:`reset_counters`."""

        return self._merge_count

    def reset_counters(self) -> None:
        self._merge_count = 0

    def _merge(self, left: Summary, right: Summary) -> Summary:
        self._merge_count += 1
        return concat(left, right)

    # ------------------------------------------------------------------
    def _check_index(self, index: int) -> None:
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError("index must be an int")
        if index < 0 or index >= self._n:
            raise IndexError(f"index {index} out of range for partition of {self._n}")

    def _check_range(self, start: int, end: int) -> None:
        if not isinstance(start, int) or isinstance(end, bool):
            raise TypeError("end must be an int")
        if not isinstance(start, int) or isinstance(start, bool):
            raise TypeError("start must be an int")
        if start < 0 or end > self._n or start > end:
            raise IndexError(
                f"bad half-open range [{start}, {end}) for partition of {self._n}"
            )

    # ------------------------------------------------------------------
    def update(self, index: int, row: Mapping[str, Any]):
        """Replace one historical record and return the recomputed node path.

        Returns ``(leaf_node, recomputed_nodes)`` where ``recomputed_nodes`` is
        the list of internal node indices from the parent of the leaf up to the
        root, in root-closest-last order.  Only these nodes (and the leaf
        itself) are touched; the rest of the partition is never scanned.
        """

        self._check_index(index)
        leaf = self._size + index
        self._tree[leaf] = leaf_summary(row)

        recomputed: List[int] = []
        node = leaf >> 1
        if node == 0:
            # Single-record tree: the leaf is itself the root and was replaced
            # in place; no parent merge is performed.
            return leaf, [leaf]
        while node:
            self._tree[node] = self._merge(
                self._tree[node << 1], self._tree[node << 1 | 1]
            )
            recomputed.append(node)
            node >>= 1
        return leaf, recomputed

    # ------------------------------------------------------------------
    def range_summary(self, start: int, end: int) -> Summary:
        """Summary of records in the half-open range ``[start, end)``."""

        self._check_range(start, end)
        left_acc = identity()
        right_acc = identity()
        l = start + self._size
        r = end + self._size
        while l < r:
            if l & 1:
                left_acc = self._merge(left_acc, self._tree[l])
                l += 1
            if r & 1:
                r -= 1
                right_acc = self._merge(self._tree[r], right_acc)
            l >>= 1
            r >>= 1
        return self._merge(left_acc, right_acc)

    def apply(self, start_value: int, start: int = 0, end: Optional[int] = None) -> int:
        """Run records ``[start, end)`` on ``start_value`` and return the output."""

        if end is None:
            end = self._n
        return evaluate(self.range_summary(start, end), start_value)

    def reverse_lookup(
        self,
        target_lo: int,
        target_hi: int,
        start: int = 0,
        end: Optional[int] = None,
        domain: Optional[IntegerInterval] = None,
    ):
        """Legal start values whose output on ``[start, end)`` hits the target."""

        if end is None:
            end = self._n
        return preimage(self.range_summary(start, end), target_lo, target_hi, domain)

    # ------------------------------------------------------------------
    def node_summary(self, node: int) -> Summary:
        """Expose a stored node summary (used for merge-consistency audits)."""

        if not 1 <= node < 2 * self._size:
            raise IndexError(f"node {node} out of range")
        return self._tree[node]

    def root_summary(self) -> Summary:
        return self._tree[1]
