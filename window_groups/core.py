"""Stateful, checkpointable GROUPS-frame window operator over sorted batches.

Input is sorted by ``(partition, order_key)`` and arrives in small batches.  A
batch boundary may fall inside a peer group (a run of equal sort keys), a peer
group may span several batches, and the last peer group of a partition is only
closed when the partition ends.  The operator never finalises a row while a
peer group that can still enter its frame is incomplete, so every published
aggregate is stable.  The complete operator state is a plain JSON-able dict:
it can be checkpointed, serialised, restored and replayed without publishing a
row twice or losing a candidate value.

Aggregates (all additive / withdrawable):

``sum``
    Sum over the non-null values of the frame; ``None`` when the frame holds no
    non-null value.
``count``
    Number of non-null values in the frame (SQL ``COUNT(value)``).
``min``
    Minimum value in the frame, backed by :class:`OrderedMultiset`, whose
    lazy-deletion heap withdraws values that were already accumulated (needed
    by ``GROUP``/``TIES`` exclusions).

Frame definition
----------------
Let ``g`` be the 0-based peer-group index of the current row, ``P`` the number
of preceding groups and ``F`` the number of following groups::

    lo = max(0, g - P)
    hi = min(n_groups - 1, g + F)

The frame is every row of groups ``lo .. hi``.  Offsets clamp at the partition
edges exactly like SQL ``GROUPS``; a forward offset never reaches into the next
partition.  ``exclusion`` removes nothing (``NO OTHERS``), the current row only
(``CURRENT ROW``), the whole peer group (``GROUP``) or the other rows of the
peer group (``TIES``).

This module is defensive only: no code generation, no network access, no
external evaluation of any kind.
"""

from __future__ import annotations

import hashlib
import heapq
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

CHECKPOINT_VERSION = 1

NO_OTHERS = "NO OTHERS"
CURRENT_ROW = "CURRENT ROW"
GROUP = "GROUP"
TIES = "TIES"
EXCLUSIONS: Tuple[str, ...] = (NO_OTHERS, CURRENT_ROW, GROUP, TIES)

AGGREGATE_NAMES: Tuple[str, ...] = ("sum", "count", "min")

_DIGEST_SEED = hashlib.sha256(b"groups-window").hexdigest()


class WindowError(ValueError):
    """Invalid configuration, invalid input or an unusable checkpoint."""


# ---------------------------------------------------------------------------
# Withdrawable multiset, the candidate store for ``min``
# ---------------------------------------------------------------------------


class OrderedMultiset:
    """Multiset with lazy deletion: O(log n) add/withdraw, cheap minimum.

    A withdrawal only pushes a tombstone; the value stays in the heap until it
    reaches the head, so withdrawing a value that was already folded into a
    published frame never needs its insertion position.  Equal values are
    tracked by count, and :meth:`peek_min` skips tombstones.
    """

    __slots__ = ("_heap", "_counts")

    def __init__(self) -> None:
        self._heap: List[Tuple[Any, bool]] = []
        self._counts: Dict[Any, int] = {}

    # -- construction / copying ---------------------------------------------

    @classmethod
    def from_values(cls, values: Iterable[Any]) -> "OrderedMultiset":
        out = cls()
        for value in values:
            out.add(value)
        return out

    def copy(self) -> "OrderedMultiset":
        out = OrderedMultiset()
        out._counts = dict(self._counts)
        out._heap = [(value, False) for value, count in self._counts.items() for _ in range(count)]
        heapq.heapify(out._heap)
        return out

    # -- mutation ------------------------------------------------------------

    def add(self, value: Any) -> None:
        self._counts[value] = self._counts.get(value, 0) + 1
        heapq.heappush(self._heap, (value, False))

    def discard(self, value: Any) -> None:
        count = self._counts.get(value)
        if not count:
            raise WindowError("cannot withdraw an absent value: %r" % (value,))
        if count == 1:
            del self._counts[value]
        else:
            self._counts[value] = count - 1
        heapq.heappush(self._heap, (value, True))

    # -- queries -------------------------------------------------------------

    def __len__(self) -> int:
        return sum(self._counts.values())

    def __bool__(self) -> bool:
        return bool(self._counts)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, OrderedMultiset):
            return NotImplemented
        return self._counts == other._counts

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "OrderedMultiset(%r)" % (self.snapshot(),)

    def peek_min(self) -> Any:
        if not self._counts:
            raise WindowError("minimum of an empty multiset")
        while self._heap:
            value, removed = self._heap[0]
            if not removed and value in self._counts:
                return value
            heapq.heappop(self._heap)
        raise WindowError("minimum bookkeeping is inconsistent")

    def snapshot(self) -> List[Any]:
        """Non-null values expanded in ascending order (JSON-able)."""
        return [value for value in sorted(self._counts) for _ in range(self._counts[value])]


# ---------------------------------------------------------------------------
# Configuration and output values
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GroupFrameSpec:
    """Window configuration for :class:`GroupsWindowOperator`."""

    partition_by: str = "partition"
    order_by: str = "order_key"
    value_column: str = "value"
    row_id_column: str = "row_id"
    preceding_groups: int = 0
    following_groups: int = 0
    exclusion: str = NO_OTHERS
    aggregates: Tuple[str, ...] = ("sum", "count", "min")

    def __post_init__(self) -> None:
        if not isinstance(self.preceding_groups, int) or not isinstance(self.following_groups, int):
            raise WindowError("group offsets must be integers")
        if self.preceding_groups < 0 or self.following_groups < 0:
            raise WindowError("group offsets must be non-negative")
        if self.exclusion not in EXCLUSIONS:
            raise WindowError("unknown exclusion: %r" % (self.exclusion,))
        if not self.aggregates:
            raise WindowError("at least one aggregate is required")
        for name in self.aggregates:
            if name not in AGGREGATE_NAMES:
                raise WindowError("unknown aggregate: %r" % (name,))
        if len(set(self.aggregates)) != len(self.aggregates):
            raise WindowError("duplicate aggregate requested")
        for column in (self.partition_by, self.order_by, self.value_column, self.row_id_column):
            if not isinstance(column, str) or not column:
                raise WindowError("column names must be non-empty strings")

    def to_state(self) -> Dict[str, Any]:
        return {
            "partition_by": self.partition_by,
            "order_by": self.order_by,
            "value_column": self.value_column,
            "row_id_column": self.row_id_column,
            "preceding_groups": self.preceding_groups,
            "following_groups": self.following_groups,
            "exclusion": self.exclusion,
            "aggregates": list(self.aggregates),
        }

    @classmethod
    def from_state(cls, state: Dict[str, Any]) -> "GroupFrameSpec":
        try:
            return cls(
                partition_by=state["partition_by"],
                order_by=state["order_by"],
                value_column=state["value_column"],
                row_id_column=state["row_id_column"],
                preceding_groups=int(state["preceding_groups"]),
                following_groups=int(state["following_groups"]),
                exclusion=state["exclusion"],
                aggregates=tuple(state["aggregates"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise WindowError("invalid checkpoint spec: %s" % (exc,)) from exc


@dataclass(frozen=True)
class WindowOutput:
    """One published row: aggregates plus the exact frame membership."""

    row_id: Any
    partition: Any
    order_key: Any
    group_index: int
    aggregates: Dict[str, Any]
    frame: Tuple[Tuple[int, Any], ...]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "row_id": self.row_id,
            "partition": self.partition,
            "order_key": self.order_key,
            "group_index": self.group_index,
            "aggregates": dict(self.aggregates),
            "frame": [[group, row_id] for group, row_id in self.frame],
        }


# ---------------------------------------------------------------------------
# Internal state
# ---------------------------------------------------------------------------


@dataclass
class _Group:
    index: int
    key: Any
    row_ids: List[Any] = field(default_factory=list)
    values: List[Optional[float]] = field(default_factory=list)
    complete: bool = False

    def to_state(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "key": self.key,
            "row_ids": list(self.row_ids),
            "values": list(self.values),
            "complete": self.complete,
        }

    @classmethod
    def from_state(cls, state: Dict[str, Any]) -> "_Group":
        return cls(
            index=int(state["index"]),
            key=state["key"],
            row_ids=list(state["row_ids"]),
            values=list(state["values"]),
            complete=bool(state["complete"]),
        )


@dataclass
class _Pending:
    """A row whose frame is still open, with its current candidate values."""

    row_id: Any
    key: Any
    group: int
    value: Optional[float]
    frame_sum: Any = 0
    frame_count: int = 0
    frame_min: OrderedMultiset = field(default_factory=OrderedMultiset)

    def to_state(self) -> Dict[str, Any]:
        return {
            "row_id": self.row_id,
            "key": self.key,
            "group": self.group,
            "value": self.value,
            "frame_sum": self.frame_sum,
            "frame_count": self.frame_count,
            "frame_min": self.frame_min.snapshot(),
        }

    @classmethod
    def from_state(cls, state: Dict[str, Any]) -> "_Pending":
        return cls(
            row_id=state["row_id"],
            key=state["key"],
            group=int(state["group"]),
            value=state["value"],
            frame_sum=state["frame_sum"],
            frame_count=int(state["frame_count"]),
            frame_min=OrderedMultiset.from_values(state["frame_min"]),
        )


def _canonical_output(output: WindowOutput) -> bytes:
    return json.dumps(output.as_dict(), sort_keys=True, separators=(",", ":"),
                      default=str).encode("utf-8")


def _chain_digest(previous: str, payload: bytes) -> str:
    return hashlib.sha256(previous.encode("ascii") + b"\x00" + payload).hexdigest()


# ---------------------------------------------------------------------------
# The operator
# ---------------------------------------------------------------------------


class GroupsWindowOperator:
    """Batched GROUPS-frame window operator with checkpointable state.

    A minimal run::

        op = GroupsWindowOperator(GroupFrameSpec(following_groups=1))
        for batch in iter_sorted_chunks(rows, [2, 3, 1]):
            outputs.extend(op.push_batch(batch))
        outputs.extend(op.finish())

    ``push_batch`` accepts ``{"partition": name, "rows": [...]}``.  When the
    partition of a batch differs from the open one, the previous partition is
    ended first (all its groups are completed and its pending rows published).
    Partitions must be contiguous in the input.

    Checkpointing::

        state = op.checkpoint()                 # plain JSON-able dict
        text = op.checkpoint_json()
        restored = GroupsWindowOperator.restore(json.loads(text))
        restored.push_batch(next_batch)

    Input rows must be sorted by ``order_key`` inside a partition, values must
    be numeric or ``None`` and row ids unique inside a partition.
    """

    def __init__(self, spec: Optional[GroupFrameSpec] = None,
                 aggregates: Optional[Sequence[str]] = None):
        if spec is None:
            spec = GroupFrameSpec()
        if aggregates is not None:
            spec = GroupFrameSpec(
                partition_by=spec.partition_by,
                order_by=spec.order_by,
                value_column=spec.value_column,
                row_id_column=spec.row_id_column,
                preceding_groups=spec.preceding_groups,
                following_groups=spec.following_groups,
                exclusion=spec.exclusion,
                aggregates=tuple(aggregates),
            )
        self.spec = spec
        self._partition_name: Any = None
        self._partition_open = False
        self._closed_partition: Any = None
        self._has_closed = False
        self._groups: Dict[int, _Group] = {}
        self._last_index = -1
        self._pending: List[_Pending] = []
        self._seen_row_ids: set = set()
        self._published_count = 0
        self._digest = _DIGEST_SEED
        self._last_published: Optional[Dict[str, Any]] = None

    # -- properties ----------------------------------------------------------

    @property
    def aggregates(self) -> Tuple[str, ...]:
        return self.spec.aggregates

    @property
    def partition(self) -> Any:
        return self._partition_name

    @property
    def partition_open(self) -> bool:
        return self._partition_open

    @property
    def pending_candidates(self) -> List[Dict[str, Any]]:
        """Current candidate values of rows that are not yet published."""
        return [p.to_state() for p in self._pending]

    @property
    def published_boundary(self) -> Dict[str, Any]:
        """How far publication has advanced (survives checkpoints)."""
        return {
            "count": self._published_count,
            "digest": self._digest,
            "last": dict(self._last_published) if self._last_published else None,
        }

    # -- input ---------------------------------------------------------------

    def start_partition(self, partition: Any) -> List[WindowOutput]:
        """Open ``partition``; it must not already be open or already closed."""
        if self._partition_open:
            raise WindowError(
                "partition %r is still open; end it before starting %r"
                % (self._partition_name, partition)
            )
        if self._has_closed and self._closed_partition == partition:
            raise WindowError("partition %r was already completed" % (partition,))
        self._partition_name = partition
        self._partition_open = True
        self._seen_row_ids = set()
        return []

    def end_partition(self) -> List[WindowOutput]:
        """Close the open partition: complete every group and publish the rest.

        The last peer group is only known to be complete here, so rows whose
        forward lookahead clamps at the partition tail are finalised now.
        """
        if not self._partition_open:
            return []
        for group in self._groups.values():
            group.complete = True
        out = self._publish_ready(finalizing=True)
        if self._pending:
            raise WindowError("internal error: pending rows after finalisation")
        self._closed_partition = self._partition_name
        self._has_closed = True
        self._partition_name = None
        self._partition_open = False
        self._groups = {}
        self._last_index = -1
        self._seen_row_ids = set()
        return out

    def push_batch(self, batch: Dict[str, Any]) -> List[WindowOutput]:
        """Push one batch, ending a previous partition if the batch switches."""
        if not isinstance(batch, dict) or "partition" not in batch or "rows" not in batch:
            raise WindowError("a batch is a dict with 'partition' and 'rows'")
        name = batch["partition"]
        rows = batch["rows"]
        if not isinstance(rows, (list, tuple)):
            raise WindowError("batch rows must be a list")
        out: List[WindowOutput] = []
        if not self._partition_open:
            out.extend(self.start_partition(name))
        elif name != self._partition_name:
            out.extend(self.end_partition())
            out.extend(self.start_partition(name))
        for row in rows:
            out.extend(self.push(row))
        return out

    def push(self, row: Dict[str, Any]) -> List[WindowOutput]:
        """Push a single row; returns outputs that became final."""
        if not self._partition_open:
            raise WindowError("push() before start_partition()")
        if not isinstance(row, dict):
            raise WindowError("input row must be a dict")
        if self.spec.partition_by in row and row[self.spec.partition_by] != self._partition_name:
            raise WindowError(
                "row partition %r does not match open partition %r"
                % (row[self.spec.partition_by], self._partition_name)
            )
        if self.spec.row_id_column not in row:
            raise WindowError("input row is missing %r" % (self.spec.row_id_column,))
        if self.spec.order_by not in row:
            raise WindowError("input row is missing %r" % (self.spec.order_by,))
        rid = row[self.spec.row_id_column]
        key = row[self.spec.order_by]
        value = row.get(self.spec.value_column)
        self._validate_value(value)
        self._check_order(key)
        try:
            hash(rid)
        except TypeError as exc:
            raise WindowError("row id must be hashable, got %r" % (rid,)) from exc
        if rid in self._seen_row_ids:
            raise WindowError(
                "duplicate %r %r inside partition %r"
                % (self.spec.row_id_column, rid, self._partition_name))
        self._seen_row_ids.add(rid)
        self._ingest(rid, key, value)
        return self._publish_ready(finalizing=False)

    def finish(self) -> List[WindowOutput]:
        """End the open partition, if any; safe to call once at the end."""
        return self.end_partition()

    # -- ingestion -----------------------------------------------------------

    @staticmethod
    def _validate_value(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise WindowError("value must be numeric or None, got %r" % (value,))

    def _check_order(self, key: Any) -> None:
        if self._last_index < 0:
            return
        last_key = self._groups[self._last_index].key
        try:
            ordered = key >= last_key
        except TypeError as exc:
            raise WindowError("order key %r is not comparable to %r" % (key, last_key)) from exc
        if not ordered:
            raise WindowError(
                "rows must arrive sorted by %r: got %r after %r"
                % (self.spec.order_by, key, last_key)
            )

    def _ingest(self, row_id: Any, key: Any, value: Optional[float]) -> None:
        if self._last_index < 0 or key != self._groups[self._last_index].key:
            if self._last_index >= 0:
                self._groups[self._last_index].complete = True
            self._last_index += 1
            self._groups[self._last_index] = _Group(index=self._last_index, key=key)
        group = self._groups[self._last_index]
        group.row_ids.append(row_id)
        group.values.append(value)

        # 1. every existing pending row whose forward reach includes this
        #    group gains the new value;
        if value is not None:
            for pending in self._pending:
                if self._last_index <= pending.group + self.spec.following_groups:
                    pending.frame_sum = pending.frame_sum + value
                    pending.frame_count += 1
                    pending.frame_min.add(value)

        # 2. the new row starts with the values of groups lo .. current.
        lo = max(0, group.index - self.spec.preceding_groups)
        pending = _Pending(row_id=row_id, key=key, group=group.index, value=value)
        for index in range(lo, group.index + 1):
            source = self._groups.get(index)
            if source is None:  # pragma: no cover - retention invariant
                raise WindowError("internal error: required group %d was dropped" % (index,))
            for candidate in source.values:
                if candidate is not None:
                    pending.frame_sum = pending.frame_sum + candidate
                    pending.frame_count += 1
                    pending.frame_min.add(candidate)
        self._pending.append(pending)

    # -- publication ---------------------------------------------------------

    def _upper(self, group_index: int) -> int:
        return min(group_index + self.spec.following_groups, self._last_index)

    def _frame_range(self, group_index: int) -> Tuple[int, int]:
        lo = max(0, group_index - self.spec.preceding_groups)
        hi = self._upper(group_index)
        return lo, hi

    def _is_ready(self, pending: _Pending, finalizing: bool) -> bool:
        if finalizing:
            return True
        target = pending.group + self.spec.following_groups
        if target > self._last_index:
            return False
        return self._groups[target].complete

    def _publish_ready(self, finalizing: bool) -> List[WindowOutput]:
        out: List[WindowOutput] = []
        index = 0
        while index < len(self._pending):
            pending = self._pending[index]
            if not self._is_ready(pending, finalizing):
                # Publication order is input order; a blocked row blocks all
                # later rows too because its frame reaches no further.
                break
            out.append(self._publish(pending))
            index += 1
        if index:
            self._pending = self._pending[index:]
            self._drop_old_groups()
        return out

    def _publish(self, pending: _Pending) -> WindowOutput:
        lo, hi = self._frame_range(pending.group)
        frame_rows: List[Tuple[int, Any]] = []
        for index in range(lo, hi + 1):
            group = self._groups.get(index)
            if group is None:  # pragma: no cover - retention invariant
                raise WindowError("internal error: frame group %d was dropped" % (index,))
            for row_id in group.row_ids:
                frame_rows.append((index, row_id))

        excluded = self._excluded_values(pending)
        derived_sum = pending.frame_sum
        derived_count = pending.frame_count
        derived_min = pending.frame_min.copy()
        for value in excluded:
            derived_sum = derived_sum - value
            derived_count -= 1
            derived_min.discard(value)

        aggregates: Dict[str, Any] = {}
        for name in self.spec.aggregates:
            if name == "sum":
                aggregates[name] = derived_sum if derived_count else None
            elif name == "count":
                aggregates[name] = derived_count
            else:
                aggregates[name] = derived_min.peek_min() if derived_min else None

        output = WindowOutput(
            row_id=pending.row_id,
            partition=self._partition_name,
            order_key=pending.key,
            group_index=pending.group,
            aggregates=aggregates,
            frame=tuple(frame_rows),
        )
        self._published_count += 1
        self._digest = _chain_digest(self._digest, _canonical_output(output))
        self._last_published = {
            "row_id": pending.row_id,
            "group": pending.group,
            "partition": self._partition_name,
        }
        return output

    def _excluded_values(self, pending: _Pending) -> List[Any]:
        exclusion = self.spec.exclusion
        if exclusion == NO_OTHERS:
            return []
        if exclusion == CURRENT_ROW:
            return [] if pending.value is None else [pending.value]
        group = self._groups[pending.group]
        peers = [value for value in group.values if value is not None]
        if exclusion == GROUP:
            return peers
        # TIES: every peer except the current row itself.
        if pending.value is not None:
            peers.remove(pending.value)
        return peers

    def _drop_old_groups(self) -> None:
        floor = max(0, self._last_index - self.spec.preceding_groups)
        for pending in self._pending:
            floor = min(floor, max(0, pending.group - self.spec.preceding_groups))
        for index in [i for i in self._groups if i < floor]:
            del self._groups[index]

    # -- checkpoint ----------------------------------------------------------

    def checkpoint(self) -> Dict[str, Any]:
        """Return a JSON-able snapshot of the complete operator state."""
        payload = {
            "version": CHECKPOINT_VERSION,
            "spec": self.spec.to_state(),
            "partition": self._partition_name,
            "partition_open": self._partition_open,
            "closed_partition": self._closed_partition,
            "has_closed": self._has_closed,
            "last_index": self._last_index,
            "groups": [self._groups[index].to_state() for index in sorted(self._groups)],
            "pending": [pending.to_state() for pending in self._pending],
            "seen_row_ids": sorted(self._seen_row_ids, key=repr) if self._partition_open else [],
            "published": {
                "count": self._published_count,
                "digest": self._digest,
                "last": dict(self._last_published) if self._last_published else None,
            },
        }
        # Sanity: the payload must survive a JSON round trip unchanged.
        json.dumps(payload, sort_keys=True)
        return payload

    def checkpoint_json(self) -> str:
        return json.dumps(self.checkpoint(), sort_keys=True)

    def fingerprint(self) -> str:
        return hashlib.sha256(self.checkpoint_json().encode("utf-8")).hexdigest()

    @classmethod
    def restore(cls, payload: Dict[str, Any]) -> "GroupsWindowOperator":
        """Rebuild an operator from :meth:`checkpoint` output."""
        if not isinstance(payload, dict):
            raise WindowError("checkpoint must be a dict")
        if payload.get("version") != CHECKPOINT_VERSION:
            raise WindowError("unsupported checkpoint version: %r" % (payload.get("version"),))
        spec = GroupFrameSpec.from_state(payload["spec"])
        op = cls(spec)
        try:
            op._partition_open = bool(payload["partition_open"])
            op._partition_name = payload["partition"]
            op._closed_partition = payload.get("closed_partition")
            op._has_closed = bool(payload.get("has_closed", op._closed_partition is not None))
            op._last_index = int(payload["last_index"])
            op._groups = {
                int(state["index"]): _Group.from_state(state)
                for state in payload["groups"]
            }
            op._pending = [_Pending.from_state(state) for state in payload["pending"]]
            op._seen_row_ids = set(payload.get("seen_row_ids") or [])
            published = payload["published"]
            op._published_count = int(published["count"])
            op._digest = published["digest"]
            op._last_published = published["last"]
        except (KeyError, TypeError, ValueError) as exc:
            raise WindowError("invalid checkpoint: %s" % (exc,)) from exc
        if op._partition_open:
            if op._last_index < 0:
                if op._groups or op._pending:
                    raise WindowError("checkpoint has groups without a group index")
        else:
            if op._groups or op._pending:
                raise WindowError("checkpoint keeps state for a closed partition")
        return op


# ---------------------------------------------------------------------------
# Batched input driver
# ---------------------------------------------------------------------------


def iter_sorted_chunks(rows: Iterable[Dict[str, Any]],
                       chunk_sizes: Sequence[int],
                       partition_column: str = "partition",
                       order_column: str = "order_key") -> Iterator[Dict[str, Any]]:
    """Cut sorted rows into small batches.

    Rows must be grouped by ``partition_column`` and sorted by ``order_column``
    inside a partition.  ``chunk_sizes`` cycles in order; a batch is cut early
    at a partition boundary, so one batch belongs to exactly one partition, and
    a short batch (partition tail) does not consume a size slot.  A boundary may
    fall anywhere, including inside a peer group.
    """
    sizes = list(chunk_sizes)
    if not sizes:
        raise WindowError("chunk_sizes must not be empty")
    for size in sizes:
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise WindowError("chunk sizes must be positive integers")

    batch: List[Dict[str, Any]] = []
    batch_partition: Any = None
    previous_partition: Any = None
    first = True
    previous_key: Any = None
    size_position = 0
    target = sizes[0]
    seen_partitions: set = set()

    def take() -> Dict[str, Any]:
        nonlocal batch, batch_partition
        chunk = {"partition": batch_partition, "rows": batch}
        batch = []
        batch_partition = None
        return chunk

    for row in rows:
        if not isinstance(row, dict) or partition_column not in row or order_column not in row:
            raise WindowError("rows need %r and %r" % (partition_column, order_column))
        partition = row[partition_column]
        key = row[order_column]
        if first or partition != previous_partition:
            if not first:
                if partition in seen_partitions:
                    raise WindowError(
                        "partitions must be contiguous: %r repeated" % (partition,))
                if batch:
                    yield take()
                size_position = 0
                target = sizes[0]
            seen_partitions.add(partition)
            previous_partition = partition
            previous_key = key
            first = False
        else:
            try:
                ordered = key >= previous_key
            except TypeError as exc:
                raise WindowError("order keys must be comparable") from exc
            if not ordered:
                raise WindowError(
                    "rows must be sorted by %r inside partition %r"
                    % (order_column, partition))
            previous_key = key

        if batch and partition != batch_partition:
            yield take()
        if not batch:
            batch_partition = partition
        batch.append(row)
        if len(batch) >= target:
            yield take()
            size_position += 1
            target = sizes[size_position % len(sizes)]
    if batch:
        yield take()


def digest_outputs(outputs: Sequence[WindowOutput], seed: str = _DIGEST_SEED) -> str:
    """Chain digest over outputs; matches ``published_boundary["digest"]``."""
    digest = seed
    for output in outputs:
        digest = _chain_digest(digest, _canonical_output(output))
    return digest


def run_batches(spec: GroupFrameSpec,
                batches: Iterable[Dict[str, Any]]) -> List[WindowOutput]:
    """Run an operator over batches and return every output in order."""
    op = GroupsWindowOperator(spec)
    outputs: List[WindowOutput] = []
    for batch in batches:
        outputs.extend(op.push_batch(batch))
    outputs.extend(op.finish())
    return outputs


def run_with_checkpoint(spec: GroupFrameSpec,
                        batches: Sequence[Dict[str, Any]],
                        checkpoint_after: int) -> Dict[str, Any]:
    """Run in two parts with a serialised checkpoint between them.

    Returns ``{"before", "checkpoint", "after", "all", "digest"}``.  The caller
    can compare ``all`` with an uninterrupted run and ``digest`` with
    :meth:`GroupsWindowOperator.published_boundary`.
    """
    if checkpoint_after < 0 or checkpoint_after > len(batches):
        raise WindowError("checkpoint_after is out of range")
    op = GroupsWindowOperator(spec)
    before: List[WindowOutput] = []
    for batch in batches[:checkpoint_after]:
        before.extend(op.push_batch(batch))
    state = op.checkpoint()
    text = json.dumps(state, sort_keys=True)
    restored = GroupsWindowOperator.restore(json.loads(text))
    after: List[WindowOutput] = []
    for batch in batches[checkpoint_after:]:
        after.extend(restored.push_batch(batch))
    after.extend(restored.finish())
    return {
        "before": before,
        "checkpoint": state,
        "restored": restored,
        "after": after,
        "all": before + after,
        "digest": restored.published_boundary["digest"],
    }


# ---------------------------------------------------------------------------
# Independent partitioned reference implementation
# ---------------------------------------------------------------------------


def reference_window(spec: GroupFrameSpec,
                     rows: Sequence[Dict[str, Any]]) -> List[WindowOutput]:
    """Brute-force reference over whole partitions (test oracle).

    Rows are partitioned and grouped, then every row's frame is materialised
    directly from the group range with the requested exclusion.  This is an
    intentionally separate, non-incremental implementation.
    """
    partitions: List[Tuple[Any, List[Dict[str, Any]]]] = []
    for row in rows:
        name = row[spec.partition_by]
        if not partitions or partitions[-1][0] != name:
            partitions.append((name, []))
        partitions[-1][1].append(row)

    outputs: List[WindowOutput] = []
    for name, part_rows in partitions:
        groups: List[List[Tuple[Any, Any]]] = []  # (row_id, value)
        keys: List[Any] = []
        for row in part_rows:
            key = row[spec.order_by]
            if not keys or key != keys[-1]:
                keys.append(key)
                groups.append([])
            groups[-1].append((row[spec.row_id_column], row.get(spec.value_column)))
        n_groups = len(groups)
        for group_index, members in enumerate(groups):
            lo = max(0, group_index - spec.preceding_groups)
            hi = min(n_groups - 1, group_index + spec.following_groups)
            frame_rows = [
                (index, row_id)
                for index in range(lo, hi + 1)
                for row_id, _value in groups[index]
            ]
            for row_id, value in members:
                kept: List[Any] = []
                for index in range(lo, hi + 1):
                    for peer_id, peer_value in groups[index]:
                        if spec.exclusion == NO_OTHERS:
                            keep = True
                        elif spec.exclusion == CURRENT_ROW:
                            keep = peer_id != row_id
                        elif spec.exclusion == GROUP:
                            keep = index != group_index
                        else:  # TIES
                            keep = not (index == group_index and peer_id != row_id)
                        if keep and peer_value is not None:
                            kept.append(peer_value)
                aggregates: Dict[str, Any] = {}
                for agg in spec.aggregates:
                    if agg == "count":
                        aggregates[agg] = len(kept)
                    elif agg == "sum":
                        aggregates[agg] = sum(kept) if kept else None
                    else:
                        aggregates[agg] = min(kept) if kept else None
                outputs.append(WindowOutput(
                    row_id=row_id,
                    partition=name,
                    order_key=keys[group_index],
                    group_index=group_index,
                    aggregates=aggregates,
                    frame=tuple(frame_rows),
                ))
    return outputs


def compare_outputs(actual: Sequence[WindowOutput],
                    expected: Sequence[WindowOutput]) -> List[str]:
    """Return a list of human-readable mismatches (empty when equal)."""
    problems: List[str] = []
    if len(actual) != len(expected):
        problems.append("row count %d != %d" % (len(actual), len(expected)))
    for index, (got, want) in enumerate(zip(actual, expected)):
        if got.row_id != want.row_id or got.partition != want.partition:
            problems.append("row %d: identity %r != %r" % (index, got, want))
            continue
        if got.group_index != want.group_index:
            problems.append("row %r: group %d != %d"
                            % (got.row_id, got.group_index, want.group_index))
        if got.frame != want.frame:
            problems.append("row %r: frame %r != %r" % (got.row_id, got.frame, want.frame))
        if got.aggregates != want.aggregates:
            problems.append("row %r: aggregates %r != %r"
                            % (got.row_id, got.aggregates, want.aggregates))
    return problems
