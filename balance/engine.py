"""Partition-level engine holding one segment tree per partition."""

from typing import Any, Mapping, Optional, Sequence

from .interval import IntegerInterval
from .tree import PartitionTree


class Engine:
    """A collection of named partitions, each executed independently in row order."""

    def __init__(self, partitions: Optional[Mapping[Any, Sequence[Mapping[str, Any]]]] = None):
        self._trees = {}
        if partitions is not None:
            for key, rows in partitions.items():
                self._trees[key] = PartitionTree(rows)

    def create_partition(self, key: Any, rows: Optional[Sequence[Mapping[str, Any]]] = None) -> PartitionTree:
        if key in self._trees:
            raise KeyError(f"partition {key!r} already exists")
        tree = PartitionTree(rows)
        self._trees[key] = tree
        return tree

    def partition(self, key: Any) -> PartitionTree:
        try:
            return self._trees[key]
        except KeyError:
            raise KeyError(f"unknown partition {key!r}") from None

    def partitions(self):
        return tuple(self._trees.keys())

    # -- thin pass-throughs for the common operations --------------------
    def update_record(self, partition: Any, index: int, row: Mapping[str, Any]):
        return self.partition(partition).update(index, row)

    def apply(
        self,
        partition: Any,
        start_value: int,
        start: int = 0,
        end: Optional[int] = None,
    ) -> int:
        return self.partition(partition).apply(start_value, start, end)

    def reverse_lookup(
        self,
        partition: Any,
        target_lo: int,
        target_hi: int,
        start: int = 0,
        end: Optional[int] = None,
        domain: Optional[IntegerInterval] = None,
    ):
        return self.partition(partition).reverse_lookup(
            target_lo, target_hi, start, end, domain
        )

    def reset_counters(self) -> None:
        for tree in self._trees.values():
            tree.reset_counters()
