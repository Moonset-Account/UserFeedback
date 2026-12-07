"""Data structures for the external-merge execution plan."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .codec import DEFAULT_CODEC, SegmentCodec


@dataclass(frozen=True)
class InitialRun:
    """One initial sorted run described by its per-key counts.

    Parameters
    ----------
    run_id:
        Stable unique identifier used in audit output (defaults to ``r{i}``).
    counts:
        Mapping of sortable key -> positive occurrence count in this run.
    size_bytes:
        Actual on-disk size of the initial segment.  When ``None`` the planner
        prices it with the configured RLE codec over ``counts``.
    """

    counts: Mapping[Any, int]
    run_id: str | None = None
    size_bytes: int | None = None

    def normalized_counts(self) -> dict[Any, int]:
        return {k: int(v) for k, v in self.counts.items()}


@dataclass(frozen=True)
class MergeStep:
    """One concrete merge operation in execution order.

    ``inputs`` / ``output`` are segment ids assigned by the planner
    (``run:<id>`` for initial runs, ``merge:<seq>`` for produced segments).
    """

    seq: int
    kind: str  # "intermediate" | "final"
    input_ids: tuple[str, ...]
    output_id: str
    output_mask: int
    read_bytes: int
    write_bytes: int
    live_before_bytes: int
    temp_peak_bytes: int
    space_after_bytes: int
    fan_in_used: int

    @property
    def io_bytes(self) -> int:
        return self.read_bytes + self.write_bytes

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "kind": self.kind,
            "inputs": list(self.input_ids),
            "output": self.output_id,
            "output_mask": self.output_mask,
            "fan_in_used": self.fan_in_used,
            "read_bytes": self.read_bytes,
            "write_bytes": self.write_bytes,
            "io_bytes": self.io_bytes,
            "temp_space_before_bytes": self.live_before_bytes,
            "temp_space_peak_bytes": self.temp_peak_bytes,
            "temp_space_after_bytes": self.space_after_bytes,
        }


@dataclass(frozen=True)
class TreeNode:
    """A node of the chosen merge tree (leaves are initial runs)."""

    node_id: str
    is_leaf: bool
    leaf_index: int | None
    mask: int
    size_bytes: int
    counts: dict[Any, int] = field(default_factory=dict)
    children: tuple["TreeNode", ...] = ()

    def to_dict(self, *, include_counts: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "node_id": self.node_id,
            "is_leaf": self.is_leaf,
            "leaf_index": self.leaf_index,
            "mask": self.mask,
            "size_bytes": self.size_bytes,
            "children": [c.to_dict(include_counts=include_counts) for c in self.children],
        }
        if include_counts:
            d["counts"] = {str(k): v for k, v in self.counts.items()}
        return d


@dataclass(frozen=True)
class ExecutionPlan:
    """The optimal feasible plan found by :func:`external_plan.planner.plan_merges`."""

    runs: tuple[InitialRun, ...]
    fan_in: int
    temp_peak_bytes: int | None
    codec_name: str
    steps: tuple[MergeStep, ...]
    tree: TreeNode
    final_counts: dict[Any, int]
    initial_temp_bytes: int
    peak_temp_bytes: int
    total_read_bytes: int
    total_write_bytes: int
    total_bytes: int
    trivial_single_run: bool = False
    optimality: str = "exhaustive-partition-shortest-path"

    @property
    def feasible(self) -> bool:
        return True

    def audit_rows(self) -> list[dict[str, Any]]:
        """Flat per-step accounting rows for recomputation/export."""
        return [s.to_dict() for s in self.steps]

    def to_dict(self, *, include_tree_counts: bool = False) -> dict[str, Any]:
        return {
            "fan_in": self.fan_in,
            "temp_peak_bytes": self.temp_peak_bytes,
            "codec": self.codec_name,
            "trivial_single_run": self.trivial_single_run,
            "initial_temp_bytes": self.initial_temp_bytes,
            "peak_temp_bytes": self.peak_temp_bytes,
            "total_read_bytes": self.total_read_bytes,
            "total_write_bytes": self.total_write_bytes,
            "total_bytes": self.total_bytes,
            "final_counts": {str(k): v for k, v in sorted(self.final_counts.items())},
            "steps": [s.to_dict() for s in self.steps],
            "tree": self.tree.to_dict(include_counts=include_tree_counts),
        }


class InfeasiblePlanError(RuntimeError):
    """Raised when no merge tree/order satisfies fan-in and disk peak."""

    def __init__(self, reason: str, *, diagnostics: Mapping[str, Any] | None = None):
        super().__init__(reason)
        self.reason = reason
        self.diagnostics = dict(diagnostics or {})


def run_size(run: InitialRun, codec: SegmentCodec = DEFAULT_CODEC) -> int:
    """Stored byte size of an initial run (explicit override or codec size)."""
    if run.size_bytes is not None:
        if run.size_bytes < 0:
            raise ValueError(f"size_bytes for run {run.run_id!r} must be non-negative")
        return int(run.size_bytes)
    return codec.encoded_size(run.counts)


def merge_counts(acc: Mapping[Any, int], other: Mapping[Any, int]) -> dict[Any, int]:
    """Add per-key counts of two segments (equal keys combine)."""
    out: dict[Any, int] = dict(acc)
    for key, count in other.items():
        out[key] = out.get(key, 0) + count
    return out


def subset_counts(runs: Sequence[InitialRun], mask: int) -> dict[Any, int]:
    """Combined counts of the runs selected by ``mask`` (bit i -> runs[i])."""
    out: dict[Any, int] = {}
    i = 0
    m = mask
    while m:
        if m & 1:
            out = merge_counts(out, runs[i].normalized_counts())
        m >>= 1
        i += 1
    return out
