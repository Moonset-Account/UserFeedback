"""B07 speech-transition counting: directed category transition tables.

Reference semantics (see B07.py ``fixture(...).ref``), reproduced exactly:

* ``-1`` is a missing frame: it is skipped **without** resetting the current
  category, so transitions spanning runs of missing frames are counted.
* ``-2`` is a genuine sentence boundary: the running category is reset to
  ``None``, so no transition is joined across the boundary.
* ``0..k-1`` is a category label.  Between two consecutive category
  observations inside one segment, a directed edge ``old -> v`` is counted
  when ``old != v``.

The returned tensor has shape ``(n, k*k)`` and dtype ``int64``; row ``i`` is
the flattened ``k x k`` transition table ``table[old*k + new]``.  Results are
identical for any partition of the rows into micro-batches.

Algorithm (dense, vectorized, per row micro-batch)
---------------------------------------------------
For every frame column ``j >= 1`` we consider the pair consisting of the
category at ``j`` and the most recent category column ``p < j`` (found with a
``cummax`` over column indices placed at category frames and ``-1``
elsewhere).  A prefix sum of ``-2`` frames tells whether any genuine boundary
lies strictly between ``p`` and ``j``; if not, the pair is exactly the pair of
consecutive observations inside one segment.  Self-pairs are dropped.  Edge
indices are counted with ``bincount`` into a per-chunk ``(B, k*k)`` table and
added to the output.

Memory design
-------------
The full ``(420, 198)`` int64 recording batch is 665280 bytes, and the output
table alone is ``420*64*8 = 215040`` bytes (210 KiB).  The default row
micro-batch is 64 (largest temporary storage ~101 KiB); the shape-derived
safe ceiling is 160 rows (largest temporary 253440 bytes, still below the
256 KiB cap) and any larger caller request is clamped to it.  The largest
allocation on the default tier-1 call is the 215040-byte output itself.

Only CPU tensors are used; thread count is left to the caller (verify.py pins
``torch.set_num_threads(1)`` for the single-thread metric).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch

#: Hard per-allocation cap from the task statement: 256 KiB.
ALLOC_LIMIT_BYTES = 256 * 1024

#: Leave a small safety margin below the hard cap when sizing chunks.
_CHUNK_BUDGET_BYTES = ALLOC_LIMIT_BYTES - 8192

#: Default requested row micro-batch (clamped to the shape-derived safe size).
DEFAULT_MICRO_BATCH = 64

MISSING = -1
BOUNDARY = -2


def resolve_k(x: torch.Tensor, k: int | None) -> int:
    """Resolve the number of categories, defaulting to ``max(x) + 1``."""
    if k is not None:
        k = int(k)
        if k < 1:
            raise ValueError(f"k must be >= 1, got {k}")
        return k
    if x.numel() == 0:
        raise ValueError("k must be supplied for an empty input tensor")
    top = int(x.max().item())
    return max(1, top + 1)


def safe_micro_batch(n: int, w: int) -> int:
    """Largest row chunk whose dense int64-width temporaries stay in budget.

    The widest per-chunk storage is an int64 ``(B, w)`` tensor (the
    ``cummax`` index output and the gathered/flat index arrays).
    """
    if n <= 0:
        return 1
    per_row = max(1, w) * 8
    return max(1, min(int(n), _CHUNK_BUDGET_BYTES // per_row))


def _as_int64(t: torch.Tensor) -> torch.Tensor:
    """Cast to int64 without copying when already int64."""
    return t if t.dtype == torch.int64 else t.to(torch.int64)


def transition_counts(
    x: torch.Tensor,
    k: int | None = None,
    *,
    micro_batch: int | None = DEFAULT_MICRO_BATCH,
    chunk_rows: int | None = None,
    batch_size: int | None = None,
) -> torch.Tensor:
    """Compute per-recording directed transition tables.

    Parameters
    ----------
    x:
        Integer CPU tensor of shape ``(n, w)`` with values in
        ``{-2, -1, 0, ..., k-1}``.
    k:
        Number of categories.  When omitted it is inferred as
        ``int(x.max()) + 1`` (at least 1).
    micro_batch / chunk_rows / batch_size:
        Requested row micro-batch size used to bound temporary allocations.
        All three names are accepted as aliases (the smallest positive
        request wins).  The effective chunk is always clamped to the
        shape-derived size that keeps every single tensor allocation at or
        below 256 KiB, so any boundary partition yields identical results.

    Returns
    -------
    torch.Tensor
        ``(n, k*k)`` int64 transition counts, equal to B07's per-sentence
        reference for every micro-batch partition.
    """
    if not isinstance(x, torch.Tensor):
        x = torch.as_tensor(x)
    if x.dim() != 2:
        raise ValueError(f"x must be a 2-D (n, w) tensor, got shape {tuple(x.shape)}")
    if x.device.type != "cpu":
        raise ValueError("transition_counts only supports CPU tensors")

    n, w = int(x.shape[0]), int(x.shape[1])
    k = resolve_k(x, k)
    k2 = k * k

    out = torch.zeros((n, k2), dtype=torch.int64, device=x.device)
    if n == 0 or w == 0:
        return out

    requests = [v for v in (micro_batch, chunk_rows, batch_size) if v is not None]
    requested = min(int(v) for v in requests) if requests else DEFAULT_MICRO_BATCH
    if requested < 1:
        raise ValueError(f"micro_batch must be >= 1, got {requested}")
    mb = min(requested, safe_micro_batch(n, w))

    # Column indices 0..w-1 as int32 for the cummax key.
    col_index = torch.arange(w, dtype=torch.int32, device=x.device)

    for start in range(0, n, mb):
        end = min(start + mb, n)
        xc = x[start:end]
        b = end - start

        is_category = xc >= 0
        is_boundary = xc == BOUNDARY

        # Prefix count of genuine boundaries up to each column.
        boundary_prefix = torch.cumsum(is_boundary.to(torch.int32), dim=1)

        # At category frames put the column index; elsewhere -1.  cummax over
        # columns then yields the column of the most recent category frame
        # at or before each position (column indices are monotone).
        col_key = torch.where(
            is_category,
            col_index.unsqueeze(0).expand(b, w),
            torch.full((), -1, dtype=torch.int32, device=x.device),
        )
        last_category_col = torch.cummax(col_key, dim=1).values  # (B, w) int32

        # Anchor candidate edges at frames j = 1..w-1.  Slice t of the
        # ``[:, 1:]`` anchor corresponds to original column j = t + 1, and
        # ``last_category_col[:, :-1]`` at t is the latest category column
        # p <= j - 1.
        prev_col = _as_int64(last_category_col[:, :-1])  # (B, w-1)
        cur_is_category = is_category[:, 1:]
        cur_boundary_prefix = boundary_prefix[:, 1:]

        prev_col_safe = prev_col.clamp_min(0)
        prev_boundary_prefix = torch.gather(
            boundary_prefix, dim=1, index=prev_col_safe
        )
        # No -2 in (p, j] (j is a category, so effectively in (p, j)) means
        # the two category frames are consecutive inside one segment.
        same_segment = (
            cur_boundary_prefix - prev_boundary_prefix
        ) == 0

        prev_label = _as_int64(torch.gather(xc, dim=1, index=prev_col_safe))
        cur_label = _as_int64(xc[:, 1:])

        edge_mask = (
            cur_is_category
            & (prev_col >= 0)
            & same_segment
            & (prev_label != cur_label)
        )

        row_index = torch.arange(b, dtype=torch.int64, device=x.device).unsqueeze(1)
        flat_index = row_index * k2 + prev_label * k + cur_label
        edge_index = flat_index[edge_mask]

        chunk_table = torch.bincount(edge_index, minlength=b * k2)
        out[start:end].add_(chunk_table.view(b, k2))

    return out


#: Aliases matching the task vocabulary / common solver naming.
count_transitions = transition_counts
solve = transition_counts


def _median(values: list[float]) -> float:
    values = sorted(values)
    return values[len(values) // 2]


def _cli(argv: list[str] | None = None) -> int:
    """Direct check/benchmark CLI: ``python3 solution.py <tier> [seed]``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    parser.add_argument("--micro-batch", type=int, default=DEFAULT_MICRO_BATCH)
    parser.add_argument("--repeats", type=int, default=11)
    args = parser.parse_args(argv)

    import importlib.util
    from time import perf_counter_ns

    root = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("B07_reference", root / "B07.py")
    b07 = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(b07)
    torch.set_num_threads(1)

    env, reference = b07.fixture(args.seed, args.tier)
    x, k = env["x"], env["k"]

    got = transition_counts(x, k, micro_batch=args.micro_batch)
    expected = reference()
    ok = torch.equal(got, expected)

    # Warm up lazy kernels, then compare medians under the same single thread.
    for _ in range(5):
        transition_counts(x, k, micro_batch=args.micro_batch)
        reference()
    ours_readings, ref_readings = [], []
    for _ in range(max(1, args.repeats)):
        t0 = perf_counter_ns()
        transition_counts(x, k, micro_batch=args.micro_batch)
        ours_readings.append((perf_counter_ns() - t0) / 1e6)
        t0 = perf_counter_ns()
        reference()
        ref_readings.append((perf_counter_ns() - t0) / 1e6)
    ours_ms = _median(ours_readings)
    ref_ms = _median(ref_readings)
    print(
        json.dumps(
            {
                "ok": bool(ok),
                "shape": list(got.shape),
                "dtype": str(got.dtype),
                "effective_micro_batch": min(
                    args.micro_batch, safe_micro_batch(x.shape[0], x.shape[1])
                ),
                "repeats": args.repeats,
                "solution_median_ms": round(ours_ms, 4),
                "reference_median_ms": round(ref_ms, 4),
                "ratio": round(ours_ms / ref_ms, 4),
                "sum": int(got.sum().item()),
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
