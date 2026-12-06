"""Sharded factorized second-order (Adafactor-style) matrix update.

The optimizer keeps only two vectors of second-order statistics for a matrix
parameter of shape ``(rows, cols)``:

* ``row_state[i]`` -- exponential mean of the squared gradient over the
  *valid* entries of logical row ``i``;
* ``col_state[j]`` -- exponential mean of the squared gradient over the
  *valid* entries of logical column ``j``.

A step is fed a set of rectangular shards that exactly tile the logical
matrix (non-uniform widths are allowed), together with a boolean validity
mask per shard.  Padding positions (mask ``False``) never participate in any
sum, count, average or normalization.

The update is reconstructed element-wise as::

    approx[i, j] = row_state[i] * col_state[j] / mean_valid_row_state
    update[i, j] = grad[i, j] / sqrt(approx[i, j] + eps)   (valid entries)
    update[i, j] = 0                                        (padding)

where ``mean_valid_row_state`` is the unweighted mean of ``row_state`` over
rows that contain at least one valid entry.  Rows or columns without any
valid entry keep their previous state value unchanged.

``decay`` is the retention factor of the exponential moving average::

    new = decay * old + (1 - decay) * current_mean

so ``decay=0`` uses the current shard statistics only and ``decay=1`` freezes
the state.
"""

from __future__ import annotations

import math
import operator
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

__all__ = [
    "DEFAULT_EPS",
    "Shard",
    "ShardingSpec",
    "StepResult",
    "Checkpoint",
    "make_shards",
    "sharded_step",
    "whole_matrix_step",
    "init_checkpoint",
    "step_from_checkpoint",
    "convert_checkpoint",
    "checkpoint_to_dict",
    "checkpoint_from_dict",
]

DEFAULT_EPS = 1e-30


# --------------------------------------------------------------------------- #
# Sharding
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Shard:
    """A rectangular block of the logical matrix.

    ``row_start`` / ``col_start`` are offsets into the logical matrix and
    ``grad`` / ``mask`` have equal shapes.  ``mask`` marks the entries that
    participate in the step; ``False`` entries are padding.
    """

    row_start: int
    col_start: int
    grad: np.ndarray
    mask: np.ndarray

    @property
    def shape(self) -> tuple[int, int]:
        return (int(self.grad.shape[0]), int(self.grad.shape[1]))


def _int_arg(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an integer, not bool")
    try:
        return operator.index(value)
    except TypeError as exc:
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}") from exc


def _split_points(total: int, widths: Sequence[int], label: str) -> tuple[int, ...]:
    if total <= 0:
        raise ValueError(f"{label} dimension must be positive, got {total}")
    if not isinstance(widths, Sequence) or isinstance(widths, (str, bytes)):
        raise TypeError(f"{label} widths must be a sequence of integers")
    if len(widths) == 0:
        raise ValueError(f"{label} widths must not be empty")
    cleaned = tuple(_int_arg(w, f"{label} width") for w in widths)
    if any(w <= 0 for w in cleaned):
        raise ValueError(f"{label} widths must all be positive, got {cleaned}")
    if sum(cleaned) != total:
        raise ValueError(
            f"{label} widths must sum to {total}, got {sum(cleaned)} from {cleaned}"
        )
    splits = [0]
    for w in cleaned:
        splits.append(splits[-1] + w)
    return tuple(splits)


@dataclass(frozen=True)
class ShardingSpec:
    """Plan describing how a logical matrix is cut into shards.

    ``axis == 0`` splits rows (each shard spans all columns); ``axis == 1``
    splits columns (each shard spans all rows).  ``splits`` are cumulative
    boundaries along ``axis``, starting at ``0`` and ending at that
    dimension's size.  Widths may differ between shards.
    """

    shape: tuple[int, int]
    axis: int
    splits: tuple[int, ...]

    def __post_init__(self) -> None:
        shape = tuple(_int_arg(v, "shape") for v in self.shape)
        if len(shape) != 2:
            raise ValueError(f"shape must have length 2, got {self.shape!r}")
        if shape[0] <= 0 or shape[1] <= 0:
            raise ValueError(f"shape dimensions must be positive, got {shape}")
        axis = _int_arg(self.axis, "axis")
        if axis not in (0, 1):
            raise ValueError(f"axis must be 0 (rows) or 1 (columns), got {axis}")
        splits = tuple(_int_arg(v, "split") for v in self.splits)
        if len(splits) < 2:
            raise ValueError("splits must contain at least two boundaries")
        if splits[0] != 0:
            raise ValueError(f"splits must start at 0, got {splits[0]}")
        if splits[-1] != shape[axis]:
            raise ValueError(
                f"splits must end at {shape[axis]} along axis {axis}, got {splits[-1]}"
            )
        if any(b <= a for a, b in zip(splits, splits[1:])):
            raise ValueError(f"splits must be strictly increasing, got {splits}")
        object.__setattr__(self, "shape", shape)
        object.__setattr__(self, "axis", axis)
        object.__setattr__(self, "splits", splits)

    @property
    def widths(self) -> tuple[int, ...]:
        return tuple(b - a for a, b in zip(self.splits, self.splits[1:]))

    @classmethod
    def rowwise(cls, shape: Sequence[int], widths: Sequence[int]) -> "ShardingSpec":
        """Split rows into shards of the given (possibly unequal) widths."""
        shape_t = tuple(_int_arg(v, "shape") for v in shape)
        if len(shape_t) != 2:
            raise ValueError(f"shape must have length 2, got {shape!r}")
        return cls(shape_t, 0, _split_points(shape_t[0], widths, "row"))

    @classmethod
    def columnwise(cls, shape: Sequence[int], widths: Sequence[int]) -> "ShardingSpec":
        """Split columns into shards of the given (possibly unequal) widths."""
        shape_t = tuple(_int_arg(v, "shape") for v in shape)
        if len(shape_t) != 2:
            raise ValueError(f"shape must have length 2, got {shape!r}")
        return cls(shape_t, 1, _split_points(shape_t[1], widths, "column"))


def _as_mask(mask: Any, shape: tuple[int, int], label: str) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError(f"{label} must be a 2-D array, got ndim={arr.ndim}")
    if arr.shape != shape:
        raise ValueError(f"{label} has shape {arr.shape}, expected {shape}")
    if arr.dtype != np.bool_:
        raise TypeError(f"{label} must be a boolean array, got dtype {arr.dtype}")
    return arr


def _as_grad(grad: Any, shape: tuple[int, int], label: str) -> np.ndarray:
    arr = np.asarray(grad)
    if arr.ndim != 2:
        raise ValueError(f"{label} must be a 2-D array, got ndim={arr.ndim}")
    if arr.shape != shape:
        raise ValueError(f"{label} has shape {arr.shape}, expected {shape}")
    return np.asarray(arr, dtype=np.float64)


def make_shards(
    grad: Any,
    mask: Any,
    spec: ShardingSpec,
) -> list[Shard]:
    """Cut a full gradient/mask pair according to ``spec``.

    ``mask=None`` means every entry is valid.
    """
    if not isinstance(spec, ShardingSpec):
        raise TypeError("spec must be a ShardingSpec")
    g = _as_grad(grad, spec.shape, "grad")
    if mask is None:
        m = np.ones(spec.shape, dtype=np.bool_)
    else:
        m = _as_mask(mask, spec.shape, "mask")
    shards: list[Shard] = []
    for start, stop in zip(spec.splits, spec.splits[1:]):
        if spec.axis == 0:
            shards.append(Shard(start, 0, g[start:stop, :], m[start:stop, :]))
        else:
            shards.append(Shard(0, start, g[:, start:stop], m[:, start:stop]))
    return shards


# --------------------------------------------------------------------------- #
# Checked inputs
# --------------------------------------------------------------------------- #
def _check_state(name: str, state: Any, length: int) -> np.ndarray:
    arr = np.asarray(state, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be 1-D, got ndim={arr.ndim}")
    if arr.shape[0] != length:
        raise ValueError(f"{name} has length {arr.shape[0]}, expected {length}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite values")
    if np.any(arr < 0.0):
        raise ValueError(f"{name} must be non-negative (squared-gradient means)")
    return arr


def _check_decay(decay: Any) -> float:
    if isinstance(decay, bool) or not isinstance(decay, (int, float, np.integer, np.floating)):
        raise TypeError(f"decay must be a real number, got {type(decay).__name__}")
    value = float(decay)
    if not math.isfinite(value):
        raise ValueError(f"decay must be finite, got {value}")
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"decay must be in [0, 1], got {value}")
    return value


def _check_eps(eps: Any) -> float:
    if isinstance(eps, bool) or not isinstance(eps, (int, float, np.integer, np.floating)):
        raise TypeError(f"eps must be a real number, got {type(eps).__name__}")
    value = float(eps)
    if not math.isfinite(value):
        raise ValueError(f"eps must be finite, got {value}")
    if value < 0.0:
        raise ValueError(f"eps must be non-negative, got {value}")
    return value


def _prepare_shards(shards: Sequence[Shard]) -> tuple[int, int, list[tuple[int, int, np.ndarray, np.ndarray]]]:
    """Validate a shard collection that must exactly tile a logical matrix."""
    if isinstance(shards, (str, bytes)) or not isinstance(shards, Sequence):
        raise TypeError("shards must be a sequence of Shard objects")
    if len(shards) == 0:
        raise ValueError("at least one shard is required")

    prepared: list[tuple[int, int, np.ndarray, np.ndarray]] = []
    max_row = 0
    max_col = 0
    for index, shard in enumerate(shards):
        if not isinstance(shard, Shard):
            raise TypeError(f"shard {index} must be a Shard, got {type(shard).__name__}")
        row_start = _int_arg(shard.row_start, f"shard {index} row_start")
        col_start = _int_arg(shard.col_start, f"shard {index} col_start")
        if row_start < 0 or col_start < 0:
            raise ValueError(
                f"shard {index} has negative offset ({row_start}, {col_start})"
            )
        g = np.asarray(shard.grad)
        if g.ndim != 2:
            raise ValueError(f"shard {index} grad must be 2-D, got ndim={g.ndim}")
        m = np.asarray(shard.mask)
        if m.ndim != 2 or m.shape != g.shape:
            raise ValueError(
                f"shard {index} mask shape {m.shape} must match grad shape {g.shape}"
            )
        if m.dtype != np.bool_:
            raise TypeError(
                f"shard {index} mask must be boolean, got dtype {m.dtype}"
            )
        if g.shape[0] == 0 or g.shape[1] == 0:
            raise ValueError(f"shard {index} must not be empty, got shape {g.shape}")
        g = np.asarray(g, dtype=np.float64)
        valid_values = g[m]
        if valid_values.size and not np.all(np.isfinite(valid_values)):
            raise ValueError(f"shard {index} has non-finite valid gradient values")
        max_row = max(max_row, row_start + g.shape[0])
        max_col = max(max_col, col_start + g.shape[1])
        prepared.append((row_start, col_start, g, m))

    if max_row == 0 or max_col == 0:
        raise ValueError("shards do not cover a non-empty logical matrix")

    coverage = np.zeros((max_row, max_col), dtype=np.int64)
    for index, (row_start, col_start, g, _m) in enumerate(prepared):
        coverage[row_start:row_start + g.shape[0], col_start:col_start + g.shape[1]] += 1
    if not np.all(coverage == 1):
        missing = np.argwhere(coverage == 0)
        duplicate = np.argwhere(coverage > 1)
        details = []
        if missing.size:
            details.append(f"{missing.shape[0]} uncovered position(s) e.g. {tuple(missing[0])}")
        if duplicate.size:
            details.append(
                f"{duplicate.shape[0]} position(s) covered more than once e.g. {tuple(duplicate[0])}"
            )
        raise ValueError("shards must exactly tile the logical matrix without overlap: " + "; ".join(details))

    return max_row, max_col, prepared


# --------------------------------------------------------------------------- #
# Step result and core update
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class StepResult:
    """Outputs of one factorized second-order update."""

    row_state: np.ndarray
    col_state: np.ndarray
    update: np.ndarray
    approx: np.ndarray
    valid_mask: np.ndarray
    row_sums: np.ndarray
    row_counts: np.ndarray
    col_sums: np.ndarray
    col_counts: np.ndarray
    valid_rows: np.ndarray
    valid_cols: np.ndarray
    mean_valid_row_state: float


def _finalize(
    full_grad: np.ndarray,
    valid_mask: np.ndarray,
    row_sums: np.ndarray,
    row_counts: np.ndarray,
    col_sums: np.ndarray,
    col_counts: np.ndarray,
    row_state: np.ndarray,
    col_state: np.ndarray,
    decay: float,
    eps: float,
) -> StepResult:
    valid_rows = row_counts > 0
    valid_cols = col_counts > 0

    new_row = row_state.copy()
    if np.any(valid_rows):
        current_row = row_sums[valid_rows] / row_counts[valid_rows]
        new_row[valid_rows] = (
            decay * row_state[valid_rows] + (1.0 - decay) * current_row
        )

    new_col = col_state.copy()
    if np.any(valid_cols):
        current_col = col_sums[valid_cols] / col_counts[valid_cols]
        new_col[valid_cols] = (
            decay * col_state[valid_cols] + (1.0 - decay) * current_col
        )

    if np.any(valid_rows):
        mean_valid_row_state = float(np.mean(new_row[valid_rows]))
    else:
        mean_valid_row_state = 0.0

    # If there is no valid row, every entry is padding and the estimate is
    # irrelevant; a guard keeps the division well-defined.
    normalizer = mean_valid_row_state if mean_valid_row_state > 0.0 else 1.0
    approx = np.outer(new_row, new_col) / normalizer

    denominator = np.sqrt(np.maximum(approx, 0.0) + eps)
    safe_grad = np.where(valid_mask, full_grad, 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        raw_update = safe_grad / denominator
    update = np.where(valid_mask, raw_update, 0.0)

    return StepResult(
        row_state=new_row,
        col_state=new_col,
        update=update,
        approx=approx,
        valid_mask=valid_mask.copy(),
        row_sums=row_sums,
        row_counts=row_counts,
        col_sums=col_sums,
        col_counts=col_counts,
        valid_rows=valid_rows,
        valid_cols=valid_cols,
        mean_valid_row_state=mean_valid_row_state,
    )


def sharded_step(
    shards: Sequence[Shard],
    row_state: Any,
    col_state: Any,
    decay: Any,
    eps: Any = DEFAULT_EPS,
) -> StepResult:
    """Run one update from rectangular shards.

    Valid squared gradients are first reduced into per-logical-row and
    per-logical-column sums and counts, then the states are updated and the
    element-wise scaled update is reconstructed.  Shards may have different
    sizes as long as they exactly tile the matrix.
    """
    rows, cols, prepared = _prepare_shards(shards)
    row_state_arr = _check_state("row_state", row_state, rows)
    col_state_arr = _check_state("col_state", col_state, cols)
    decay_f = _check_decay(decay)
    eps_f = _check_eps(eps)

    full_grad = np.zeros((rows, cols), dtype=np.float64)
    valid_mask = np.zeros((rows, cols), dtype=np.bool_)
    row_sums = np.zeros(rows, dtype=np.float64)
    row_counts = np.zeros(rows, dtype=np.int64)
    col_sums = np.zeros(cols, dtype=np.float64)
    col_counts = np.zeros(cols, dtype=np.int64)

    for row_start, col_start, g, m in prepared:
        masked = np.where(m, g, 0.0)
        squared = masked * masked
        row_slice = slice(row_start, row_start + g.shape[0])
        col_slice = slice(col_start, col_start + g.shape[1])
        full_grad[row_slice, col_slice] = masked
        valid_mask[row_slice, col_slice] |= m
        row_sums[row_slice] += squared.sum(axis=1)
        row_counts[row_slice] += m.sum(axis=1).astype(np.int64)
        col_sums[col_slice] += squared.sum(axis=0)
        col_counts[col_slice] += m.sum(axis=0).astype(np.int64)

    return _finalize(
        full_grad,
        valid_mask,
        row_sums,
        row_counts,
        col_sums,
        col_counts,
        row_state_arr,
        col_state_arr,
        decay_f,
        eps_f,
    )


def whole_matrix_step(
    grad: Any,
    mask: Any,
    row_state: Any,
    col_state: Any,
    decay: Any,
    eps: Any = DEFAULT_EPS,
) -> StepResult:
    """Reference update performed on the full matrix (no sharding).

    ``mask=None`` means every entry is valid.  This is the behaviour that
    sharded steps must reproduce element-wise.
    """
    g = np.asarray(grad)
    if g.ndim != 2:
        raise ValueError(f"grad must be 2-D, got ndim={g.ndim}")
    if g.shape[0] == 0 or g.shape[1] == 0:
        raise ValueError(f"grad must not be empty, got shape {g.shape}")
    g = np.asarray(g, dtype=np.float64)
    if mask is None:
        m = np.ones(g.shape, dtype=np.bool_)
    else:
        m = _as_mask(mask, g.shape, "mask")
    if np.any(m) and not np.all(np.isfinite(g[m])):
        raise ValueError("grad has non-finite valid values")

    row_state_arr = _check_state("row_state", row_state, g.shape[0])
    col_state_arr = _check_state("col_state", col_state, g.shape[1])
    decay_f = _check_decay(decay)
    eps_f = _check_eps(eps)

    masked = np.where(m, g, 0.0)
    squared = masked * masked
    row_sums = squared.sum(axis=1)
    row_counts = m.sum(axis=1).astype(np.int64)
    col_sums = squared.sum(axis=0)
    col_counts = m.sum(axis=0).astype(np.int64)

    return _finalize(
        masked,
        m,
        row_sums,
        row_counts,
        col_sums,
        col_counts,
        row_state_arr,
        col_state_arr,
        decay_f,
        eps_f,
    )


# --------------------------------------------------------------------------- #
# Checkpoints
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Checkpoint:
    """Global factorized state plus the sharding plan of the next step."""

    row_state: np.ndarray
    col_state: np.ndarray
    decay: float
    step: int = 0
    sharding: ShardingSpec | None = None

    def __post_init__(self) -> None:
        row_state = np.asarray(self.row_state, dtype=np.float64)
        col_state = np.asarray(self.col_state, dtype=np.float64)
        if row_state.ndim != 1:
            raise ValueError(f"row_state must be 1-D, got ndim={row_state.ndim}")
        if col_state.ndim != 1:
            raise ValueError(f"col_state must be 1-D, got ndim={col_state.ndim}")
        if row_state.shape[0] == 0 or col_state.shape[0] == 0:
            raise ValueError("checkpoint state vectors must not be empty")
        _check_state("row_state", row_state, row_state.shape[0])
        _check_state("col_state", col_state, col_state.shape[0])
        decay = _check_decay(self.decay)
        step = _int_arg(self.step, "step")
        if step < 0:
            raise ValueError(f"step must be non-negative, got {step}")
        if self.sharding is not None:
            if not isinstance(self.sharding, ShardingSpec):
                raise TypeError("sharding must be a ShardingSpec or None")
            if self.sharding.shape != (row_state.shape[0], col_state.shape[0]):
                raise ValueError(
                    f"sharding shape {self.sharding.shape} does not match checkpoint "
                    f"shape {(row_state.shape[0], col_state.shape[0])}"
                )
        object.__setattr__(self, "row_state", row_state)
        object.__setattr__(self, "col_state", col_state)
        object.__setattr__(self, "decay", decay)
        object.__setattr__(self, "step", step)

    @property
    def shape(self) -> tuple[int, int]:
        return (int(self.row_state.shape[0]), int(self.col_state.shape[0]))


def init_checkpoint(
    shape: Sequence[int],
    decay: Any = 0.9,
    fill: Any = 0.0,
    sharding: ShardingSpec | None = None,
) -> Checkpoint:
    """Create a fresh checkpoint with constant row/column state."""
    shape_t = tuple(_int_arg(v, "shape") for v in shape)
    if len(shape_t) != 2:
        raise ValueError(f"shape must have length 2, got {shape!r}")
    if shape_t[0] <= 0 or shape_t[1] <= 0:
        raise ValueError(f"shape dimensions must be positive, got {shape_t}")
    fill_f = float(fill)
    if not math.isfinite(fill_f) or fill_f < 0.0:
        raise ValueError(f"fill must be a finite non-negative number, got {fill_f}")
    if sharding is not None and sharding.shape != shape_t:
        raise ValueError(
            f"sharding shape {sharding.shape} does not match requested shape {shape_t}"
        )
    return Checkpoint(
        row_state=np.full(shape_t[0], fill_f, dtype=np.float64),
        col_state=np.full(shape_t[1], fill_f, dtype=np.float64),
        decay=decay,
        step=0,
        sharding=sharding,
    )


def step_from_checkpoint(
    checkpoint: Checkpoint,
    shards: Sequence[Shard],
    eps: Any = DEFAULT_EPS,
) -> tuple[Checkpoint, StepResult]:
    """Advance a checkpoint by one sharded step.

    The decay rate stored in the checkpoint is used.  A new checkpoint is
    returned with ``step + 1``; its sharding plan is carried over unchanged.
    """
    if not isinstance(checkpoint, Checkpoint):
        raise TypeError("checkpoint must be a Checkpoint")
    result = sharded_step(
        shards,
        checkpoint.row_state,
        checkpoint.col_state,
        checkpoint.decay,
        eps,
    )
    if checkpoint.sharding is not None and checkpoint.sharding.shape != result.update.shape:
        raise ValueError(
            f"checkpoint sharding shape {checkpoint.sharding.shape} does not match "
            f"shard tiling shape {result.update.shape}"
        )
    updated = Checkpoint(
        row_state=result.row_state,
        col_state=result.col_state,
        decay=checkpoint.decay,
        step=checkpoint.step + 1,
        sharding=checkpoint.sharding,
    )
    return updated, result


def convert_checkpoint(checkpoint: Checkpoint, spec: ShardingSpec) -> Checkpoint:
    """Re-plan a checkpoint for a different sharding axis or widths.

    The row/column state vectors are global and therefore independent of how
    the matrix is cut.  Conversion validates the logical shape and returns a
    new checkpoint carrying ``spec``; the decay rate, step counter and state
    values are preserved exactly.
    """
    if not isinstance(checkpoint, Checkpoint):
        raise TypeError("checkpoint must be a Checkpoint")
    if not isinstance(spec, ShardingSpec):
        raise TypeError("spec must be a ShardingSpec")
    if checkpoint.shape != spec.shape:
        raise ValueError(
            f"checkpoint shape {checkpoint.shape} does not match sharding spec shape "
            f"{spec.shape}"
        )
    return Checkpoint(
        row_state=checkpoint.row_state.copy(),
        col_state=checkpoint.col_state.copy(),
        decay=checkpoint.decay,
        step=checkpoint.step,
        sharding=spec,
    )


def checkpoint_to_dict(checkpoint: Checkpoint) -> dict[str, Any]:
    """Convert a checkpoint into JSON-friendly plain Python data."""
    if not isinstance(checkpoint, Checkpoint):
        raise TypeError("checkpoint must be a Checkpoint")
    return {
        "row_state": [float(v) for v in checkpoint.row_state],
        "col_state": [float(v) for v in checkpoint.col_state],
        "decay": float(checkpoint.decay),
        "step": int(checkpoint.step),
        "sharding": None
        if checkpoint.sharding is None
        else {
            "shape": [int(v) for v in checkpoint.sharding.shape],
            "axis": int(checkpoint.sharding.axis),
            "splits": [int(v) for v in checkpoint.sharding.splits],
        },
    }


def checkpoint_from_dict(data: Mapping[str, Any]) -> Checkpoint:
    """Rebuild a checkpoint from :func:`checkpoint_to_dict` output."""
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping")
    try:
        row_state = data["row_state"]
        col_state = data["col_state"]
        decay = data["decay"]
        step = data.get("step", 0)
    except KeyError as exc:
        raise ValueError(f"missing checkpoint field: {exc.args[0]}") from exc
    raw_sharding = data.get("sharding")
    sharding = None
    if raw_sharding is not None:
        if not isinstance(raw_sharding, Mapping):
            raise TypeError("sharding entry must be a mapping or None")
        try:
            sharding = ShardingSpec(
                shape=tuple(raw_sharding["shape"]),
                axis=raw_sharding["axis"],
                splits=tuple(raw_sharding["splits"]),
            )
        except KeyError as exc:
            raise ValueError(f"missing sharding field: {exc.args[0]}") from exc
    return Checkpoint(
        row_state=np.asarray(row_state, dtype=np.float64),
        col_state=np.asarray(col_state, dtype=np.float64),
        decay=decay,
        step=step,
        sharding=sharding,
    )
