"""Rotated-selection point assignment, matching ``B11.fixture(...)['ref']``.

Background
----------
For a convex selection polygon ``P`` with vertices ``(u_i, v_i)`` the reference
computes one cross product per edge for a query point ``(X, Y)``::

    s_i = (w_i - u_i) * (Y - v_i) - (z_i - v_i) * (X - u_i)

and reports the point as selected when ``min(s) >= 0 or max(s) <= 0``.

Two consequences matter:

* The test is orientation agnostic.  Reversing the vertex order flips every
  ``s_i`` and leaves ``min/max`` untouched.  A batch implementation that instead
  uses ``all(s >= 0)`` (or ``all(s <= 0)``) silently rejects every point of a
  reversed polygon, so batch and per-image output disagree.
* A point exactly *on* an edge has ``s_i == 0`` for that edge.  With the
  remaining signs sharing one orientation the point is selected; a point that
  merely lies inside the axis-aligned bounding box produces both positive and
  negative signs and is rejected.  Vertices are the special case with two zero
  signs and are always selected (for a non-degenerate polygon).

This module reproduces the reference bit for bit with chunked tensor code.  No
single tensor allocated during a call -- output included -- is larger than
``max_alloc_bytes`` (320 KiB by default), so a call returning 120 000 verdicts
stays inside the budget.
"""

from __future__ import annotations

from typing import Optional, Sequence

import torch

#: No single tensor allocated by :func:`inside_mask` (output included) may be
#: larger than this.
MAX_ALLOC_BYTES = 320 * 1024

#: Largest coordinate range for which int32 cross products cannot overflow
#: (``2 * R * R <= 2**31 - 1``).
_INT32_SPAN_LIMIT = 32767

__all__ = [
    "MAX_ALLOC_BYTES",
    "inside_mask",
    "inside_mask_ordered",
    "chunk_rows",
]


def _tensor(value) -> torch.Tensor:
    return value if isinstance(value, torch.Tensor) else torch.as_tensor(value)


def _flatten_inputs(x, y, polygon):
    x = _tensor(x)
    y = _tensor(y)
    polygon = _tensor(polygon)
    if x.shape != y.shape:
        raise ValueError(
            f"x and y must have the same shape, got {tuple(x.shape)} and {tuple(y.shape)}"
        )
    if x.dim() < 1:
        raise ValueError("query points need at least one dimension")
    if polygon.dim() not in (2, 3) or polygon.shape[-1] != 2:
        raise ValueError("polygon must have shape (edges, 2) or (batch, edges, 2)")
    q = int(x.shape[-1])
    shape = x.shape
    b = 1
    for dim in shape[:-1]:
        b *= int(dim)
    xf = x.reshape(b, q)
    yf = y.reshape(b, q)
    if polygon.dim() == 2:
        poly = polygon.reshape(1, polygon.shape[0], 2).expand(b, -1, 2)
    else:
        poly_batch = int(polygon.shape[0])
        for dim in polygon.shape[1:-2]:
            poly_batch *= int(dim)
        poly = polygon.reshape(poly_batch, polygon.shape[-2], 2)
        if poly.shape[0] == 1 and b != 1:
            poly = poly.expand(b, -1, -1)
        elif poly.shape[0] != b:
            raise ValueError(
                f"polygon batch ({poly.shape[0]}) does not match query batch ({b})"
            )
    if poly.shape[1] < 1:
        raise ValueError("a selection polygon needs at least one vertex")
    return xf, yf, poly, shape, q


def _compute_dtype(tensors: Sequence[torch.Tensor]) -> torch.dtype:
    """Pick an exact integer dtype when possible, else float64.

    Integer inputs keep the reference's exact arithmetic.  int32 is used when
    every cross product provably fits; otherwise int64.  Any floating input
    switches to float64, whose multiply/subtract ordering matches the
    reference's Python floats bit for bit.

    The safe bound uses the *union* coordinate range ``R``: each cross product
    is a difference of two products of two coordinates, so ``|s| <= 2R^2``.
    ``2 * _INT32_SPAN_LIMIT**2`` stays below ``2**31 - 1``.
    """
    if any(t.is_floating_point() or t.is_complex() for t in tensors):
        return torch.float64
    lo = None
    hi = None
    for t in tensors:
        if t.numel():
            t_lo = int(t.min())
            t_hi = int(t.max())
            lo = t_lo if lo is None else min(lo, t_lo)
            hi = t_hi if hi is None else max(hi, t_hi)
    if lo is None:
        return torch.int32
    return torch.int32 if hi - lo <= _INT32_SPAN_LIMIT else torch.int64


def _itemsize(dtype: torch.dtype) -> int:
    return 8 if dtype in (torch.int64, torch.float64) else 4


def chunk_rows(q: int, itemsize: int, max_alloc_bytes: int = MAX_ALLOC_BYTES) -> int:
    """Rows per tensor chunk so one coordinate buffer fits the allocation cap."""
    if q <= 0:
        return 1
    return max(1, int(max_alloc_bytes) // (int(q) * int(itemsize)))


def _input_itemsize(tensors: Sequence[torch.Tensor]) -> int:
    widest = 4
    for t in tensors:
        if t.element_size() > widest:
            widest = t.element_size()
    return widest


def _rows_for(
    q: int,
    inputs: Sequence[torch.Tensor],
    compute_dtype: torch.dtype,
    max_alloc_bytes: int,
) -> int:
    """Chunk size that keeps every per-chunk tensor inside the budget.

    A chunk holds the raw-dtype row copies (a gather, or a slice view that
    ``.to()`` copies) *and* the widened compute buffers at the same time, so the
    row count is sized by the wider of the two element sizes.
    """
    widest = max(_input_itemsize(inputs), _itemsize(compute_dtype))
    return chunk_rows(q, widest, max_alloc_bytes)


def _run(
    xf: torch.Tensor,
    yf: torch.Tensor,
    poly: torch.Tensor,
    dest: torch.Tensor,
    rows: int,
    gather: Optional[torch.Tensor],
) -> None:
    """Evaluate ``xf``/``yf``/``poly`` and write the verdicts into ``dest``.

    ``dest`` is indexed in *source* order when ``gather`` is ``None``.  When
    ``gather`` is given it names, for each presented row, the source image that
    row came from; verdicts are scattered back to those source rows so the
    caller can keep the presentation order and the source order separate without
    materialising a gathered copy of the inputs.
    """
    presented = int(gather.numel()) if gather is not None else int(xf.shape[0])
    q = int(xf.shape[1])
    edges = int(poly.shape[1])
    dtype = _compute_dtype((xf, yf, poly))

    for start in range(0, presented, rows):
        stop = min(presented, start + rows)
        n = stop - start
        src = gather[start:stop] if gather is not None else None

        X = (xf[src] if src is not None else xf[start:stop]).to(dtype)
        Y = (yf[src] if src is not None else yf[start:stop]).to(dtype)
        P = (poly[src] if src is not None else poly[start:stop]).to(dtype)

        nxt = torch.roll(P, shifts=-1, dims=1)
        U = P[..., 0]                      # (n, edges)
        V = P[..., 1]
        DX = nxt[..., 0] - U
        DY = nxt[..., 1] - V

        b1 = torch.empty_like(X)
        b2 = torch.empty_like(X)
        cross = torch.empty_like(X)
        probe = torch.empty((n, q), dtype=torch.bool)
        has_pos = torch.zeros((n, q), dtype=torch.bool)
        has_neg = torch.zeros((n, q), dtype=torch.bool)

        for i in range(edges):
            u = U[:, i : i + 1]
            v = V[:, i : i + 1]
            dx = DX[:, i : i + 1]
            dy = DY[:, i : i + 1]

            torch.sub(Y, v, out=b1)
            torch.mul(b1, dx, out=b1)
            torch.sub(X, u, out=b2)
            torch.mul(b2, dy, out=b2)
            torch.sub(b1, b2, out=cross)

            torch.gt(cross, 0, out=probe)
            has_pos.logical_or_(probe)
            torch.lt(cross, 0, out=probe)
            has_neg.logical_or_(probe)

        # selected <=> not (a positive sign and a negative sign both appear)
        torch.logical_and(has_pos, has_neg, out=probe)
        torch.logical_not(probe, out=probe)
        if src is not None:
            dest[src] = probe
        else:
            dest[start:stop] = probe


def inside_mask(
    x,
    y,
    polygon,
    *,
    rows: Optional[int] = None,
    max_alloc_bytes: int = MAX_ALLOC_BYTES,
    out: Optional[torch.Tensor] = None,
) -> torch.Tensor:
    """Return a boolean mask, same shape as ``x``, selecting the points inside.

    Parameters
    ----------
    x, y:
        Query coordinates with shape ``(*batch, q)``.  A single image may be
        passed as a one-dimensional ``(q,)`` tensor.
    polygon:
        Selection vertices with shape ``(edges, 2)`` (one selection shared by
        every image) or ``(*batch, edges, 2)`` (one selection per image).
        Clockwise and counter-clockwise vertex order are both accepted, as are
        points lying exactly on an edge.
    rows:
        Images evaluated per tensor chunk.  ``None`` derives the largest chunk
        that keeps a single allocation within ``max_alloc_bytes``.
    max_alloc_bytes:
        Per-allocation ceiling in bytes; 320 KiB by default.  Every working
        buffer obeys it.  The returned mask is one allocation that cannot be
        chunked away, so callers who hand in more than ``max_alloc_bytes``
        verdicts at once necessarily allocate a mask larger than the ceiling;
        for the shipped 250x480 case (120 000 verdicts = 120 000 bytes) the mask
        is well inside it.
    out:
        Optional boolean tensor to fill in place, same shape as ``x``.
    """
    xf, yf, poly, shape, q = _flatten_inputs(x, y, polygon)
    b = int(xf.shape[0])
    if out is not None:
        if out.shape != shape:
            raise ValueError(f"out must have shape {tuple(shape)}, got {tuple(out.shape)}")
        if out.dtype != torch.bool:
            raise ValueError("out must be a boolean tensor")
        result = out
    else:
        result = torch.empty(shape, dtype=torch.bool)
    if b == 0 or q == 0:
        return result
    flat = result.reshape(b, q)

    dtype = _compute_dtype((xf, yf, poly))
    step = int(rows) if rows else _rows_for(q, (xf, yf, poly), dtype, max_alloc_bytes)
    step = max(1, min(step, b))
    _run(xf, yf, poly, flat, step, None)
    return result


def inside_mask_ordered(
    x,
    y,
    polygon,
    order,
    *,
    total: Optional[int] = None,
    rows: Optional[int] = None,
    max_alloc_bytes: int = MAX_ALLOC_BYTES,
) -> torch.Tensor:
    """Evaluate a reordered small batch and put every verdict back on its image.

    ``x``, ``y`` and ``polygon`` are given in *original* image order.  ``order``
    is the sequence of original image ids as presented to the batched model
    (any permutation, optionally of a subset).  Row ``k`` of the model input is
    image ``order[k]``; the returned mask is indexed by the original image id,
    so row ``i`` always holds image ``i``'s verdicts.

    ``total`` is the number of original images; it defaults to the supplied
    batch size.  Images that ``order`` does not mention are left ``False``.
    """
    order_t = torch.as_tensor(order, dtype=torch.long)
    if order_t.dim() != 1:
        raise ValueError("order must be one dimension")

    xf, yf, poly, shape, q = _flatten_inputs(x, y, polygon)
    b = int(xf.shape[0])
    k = int(order_t.numel())
    if k == 0:
        n_total = int(total) if total is not None else b
        return torch.full((n_total,) + tuple(shape[1:]), False, dtype=torch.bool)
    if int(order_t.min()) < 0 or int(order_t.max()) >= b:
        raise ValueError("order contains an image id outside the supplied batch")
    if total is None:
        total = b
    total = int(total)
    if total < b:
        raise ValueError("total must cover every supplied image")

    flat_out = torch.empty((total, q), dtype=torch.bool)
    covered = torch.zeros(total, dtype=torch.bool)
    covered[order_t] = True
    if not bool(covered.all()):
        flat_out.zero_()

    dtype = _compute_dtype((xf, yf, poly))
    step = int(rows) if rows else _rows_for(q, (xf, yf, poly), dtype, max_alloc_bytes)
    step = max(1, min(step, k))
    # The gather happens chunk by chunk inside ``_run``, so the presented-order
    # copies never exceed the allocation budget.
    _run(xf, yf, poly, flat_out, step, order_t)
    return flat_out.reshape((total,) + tuple(shape[1:]))


def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    import json
    import time

    import B11

    p = argparse.ArgumentParser(description="rotated-selection point assignment")
    p.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    p.add_argument("seed", type=int, nargs="?", default=17)
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--all", action="store_true")
    args = p.parse_args(argv)

    torch.set_num_threads(1)
    data, reference = B11.fixture(args.seed, args.tier)
    expected = reference()

    reference_ms = []
    for _ in range(max(1, args.repeats)):
        start = time.perf_counter_ns()
        reference()
        reference_ms.append((time.perf_counter_ns() - start) / 1e6)

    readings = []
    for _ in range(max(1, args.repeats)):
        start = time.perf_counter_ns()
        result = inside_mask(data["x"], data["y"], data["polygon"])
        readings.append((time.perf_counter_ns() - start) / 1e6)

    values = result.tolist() if args.all else result.ravel()[:12].tolist()
    print(
        json.dumps(
            {
                "shape": list(result.shape),
                "values": values,
                "elapsed_ms": sorted(readings)[len(readings) // 2],
                "reference_ms": sorted(reference_ms)[len(reference_ms) // 2],
                "matches_reference": bool(torch.equal(result, expected)),
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
