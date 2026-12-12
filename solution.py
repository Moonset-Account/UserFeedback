"""Window readings of piecewise-constant, signed acoustic contributions.

The model describes each recording as a sequence of adjacent segments::

    bounds: [n, w + 1] int64, non-decreasing per row
    value:  [n, w]     int64, signed constant carried by each segment

Segment ``k`` of recording ``i`` covers ``[bounds[i, k], bounds[i, k + 1])``
and contributes ``value[i, k]`` per unit of time.  A caller asks for the signed
cumulative contribution inside an arbitrary window ``[span, end]``.  The window
may start before the recording, end past its last sample, straddle both ends
at once, or lie completely outside it, and every recording has its own length.
The reading is therefore taken over the window intersected with *that
recording's* real extent::

    reading[i, j] = ∫_{[l, r] ∩ [s_i, t_i]} f_i(x) dx
                  = P_i(r') - P_i(l')

    s_i = bounds[i, 0],  t_i = bounds[i, -1]
    r' = clamp(r, s_i, t_i),  l' = clamp(l, s_i, t_i)
    P_i(x) = ∫_{s_i}^x f_i   (the per-recording prefix integral)

P_i is piecewise linear: on segment k it equals
``prefix[i, k] + value[i, k] * (x - bounds[i, k])``.  So one reading is two
interpolated lookups and a subtraction against a table shared by all windows
of that recording.  Using one global length for all recordings -- or reading
the flat table with a recording index that drifts when the ask crosses the
edges -- is exactly what shifts the per-window readings while a whole-segment
check still passes.

Integer models stay in int64, so readings are exactly equal to a per-segment
reference (no floating point rounding).  Each window is evaluated
independently of its neighbours, and rows are processed in blocks whose
tensors all stay within ``max_alloc_bytes`` (output included); splitting a
request into micro-batches and re-assembling by original position therefore
returns bit-identical values.
"""

from __future__ import annotations

import torch
import torch.nn.functional as F

#: Ceiling for a single CPU tensor allocation made here, output included.
MAX_ALLOC_BYTES = 512 * 1024

#: Element dtypes that force float64 evaluation (integer dtypes stay exact).
_FLOAT_DTYPES = frozenset(
    {torch.float16, torch.bfloat16, torch.float32, torch.float64}
)


def _element_bytes(dtype: torch.dtype) -> int:
    return torch.empty((), dtype=dtype).element_size()


def _work_dtype(*tensors: torch.Tensor) -> torch.dtype:
    """Pick a dtype that keeps readings exact against the reference."""
    for t in tensors:
        if t.dtype in _FLOAT_DTYPES:
            return torch.float64
    return torch.int64


def _validate(bounds: torch.Tensor, value: torch.Tensor) -> None:
    if bounds.dim() != 2 or value.dim() != 2:
        raise ValueError("bounds and value must be 2-D")
    n, w1 = bounds.shape
    if value.shape != (n, w1 - 1):
        raise ValueError(
            "expected value [n, w] next to bounds [n, w+1], got "
            f"{tuple(value.shape)} and {tuple(bounds.shape)}"
        )
    if n < 1 or w1 < 2:
        raise ValueError("a model needs at least one recording and one segment")


def prefix_integral(bounds: torch.Tensor, value: torch.Tensor) -> torch.Tensor:
    """Return ``prefix`` with ``prefix[:, k] = ∫_{bounds[:, 0]}^{bounds[:, k]} f``.

    ``prefix`` has shape ``[n, w + 1]`` and dtype int64 (float64 for float
    models); ``prefix[:, -1]`` is the signed total of the whole recording.
    """
    _validate(bounds, value)
    dtype = _work_dtype(bounds, value)
    b = bounds.to(dtype)
    v = value.to(dtype)
    return F.pad((v * (b[:, 1:] - b[:, :-1])).cumsum(1), (1, 0))


def _read_block(
    bounds: torch.Tensor,
    value: torch.Tensor,
    prefix: torch.Tensor,
    lo: torch.Tensor,
    hi: torch.Tensor,
    dtype: torch.dtype,
) -> torch.Tensor:
    """Read ``[rows, q]`` windows for one row block of the model."""
    rows = bounds.shape[0]
    q = lo.numel() // rows
    w = bounds.shape[1] - 1
    b = bounds.contiguous().to(dtype)
    v = value.contiguous().to(dtype)
    p = prefix.contiguous().to(dtype)

    start = b[:, :1]  # first sample of each recording
    total = b[:, -1:]  # last sample, i.e. its real extent
    l_raw = lo.to(dtype).reshape(rows, q)
    h_raw = hi.to(dtype).reshape(rows, q)

    # Intersect with the recording's own extent.  A window entirely before or
    # after it collapses onto one endpoint, where P is 0 or the signed total,
    # so its reading is 0 -- never a contribution borrowed from a neighbour.
    l = l_raw.clamp(min=start, max=total)
    h = h_raw.clamp(min=start, max=total)

    # Segment index of a time x: half-open spans, so x == bounds[:, k] belongs
    # to segment k (right=True); the clamp keeps x == total on the last one.
    kl = (torch.searchsorted(b, l, right=True) - 1).clamp_(0, w - 1)
    kh = (torch.searchsorted(b, h, right=True) - 1).clamp_(0, w - 1)

    pl = p.gather(1, kl) + v.gather(1, kl) * (l - b.gather(1, kl))
    ph = p.gather(1, kh) + v.gather(1, kh) * (h - b.gather(1, kh))
    read = ph - pl

    # An inverted request (end < span) has no interior; the per-segment
    # reference reports zero for it.
    return read.masked_fill_(l_raw >= h_raw, 0)


def _row_block_rows(w: int, q: int, dtype: torch.dtype, max_bytes: int) -> int:
    """Rows per block so every ``[rows, max(w+1, q)]`` tensor stays capped."""
    per_row = max(w + 1, q) * _element_bytes(dtype)
    return max(1, int(max_bytes) // per_row)


def window_readings(
    bounds: torch.Tensor,
    value: torch.Tensor,
    span: torch.Tensor,
    end: torch.Tensor,
    *,
    prefix: torch.Tensor | None = None,
    max_alloc_bytes: int = MAX_ALLOC_BYTES,
    block_rows: int | None = None,
) -> torch.Tensor:
    """Read every requested window against its own recording extent.

    Parameters
    ----------
    bounds, value:
        Piecewise-constant model, shapes ``[n, w+1]`` and ``[n, w]``.
    span, end:
        Window edges, shape ``[n, q]``, or ``[n]`` for one window per
        recording.  ``span`` may be negative and ``end`` may pass the end of
        the recording.
    prefix:
        Optional table from :func:`prefix_integral`; reuse it when many
        requests hit the same recordings.
    max_alloc_bytes:
        Ceiling for each CPU tensor allocation made here, output included.
    block_rows:
        Override the per-block row count (default derived from
        ``max_alloc_bytes``).

    Returns
    -------
    torch.Tensor
        Shape ``[n, q]``, int64 for integer models, float64 otherwise.
    """
    _validate(bounds, value)
    if span.dim() == 1:
        span = span.unsqueeze(1)
    if end.dim() == 1:
        end = end.unsqueeze(1)
    if span.shape != end.shape:
        raise ValueError(
            "span and end must have equal shape, got "
            f"{tuple(span.shape)} and {tuple(end.shape)}"
        )
    n, q = span.shape
    if n != bounds.shape[0]:
        raise ValueError(
            f"window batch {n} does not match {bounds.shape[0]} recordings"
        )

    dtype = _work_dtype(bounds, value, span, end)
    w = bounds.shape[1] - 1
    if prefix is None:
        prefix = prefix_integral(bounds, value)
    rows = _row_block_rows(w, q, dtype, max_alloc_bytes)
    if block_rows:
        rows = max(1, int(block_rows))

    out = torch.empty((n, q), dtype=dtype)
    for i0 in range(0, n, rows):
        i1 = min(n, i0 + rows)
        out[i0:i1] = _read_block(
            bounds[i0:i1],
            value[i0:i1],
            prefix[i0:i1],
            span[i0:i1],
            end[i0:i1],
            dtype,
        )
    return out


def solve(data: dict) -> torch.Tensor:
    """Read the windows of a fixture dict (``bounds``, ``value``, ``span``, ``end``)."""
    return window_readings(data["bounds"], data["value"], data["span"], data["end"])


class WindowReader:
    """Read windows repeatedly against one fixed piecewise-constant model.

    The prefix table is built once on construction, so requests -- whole,
    micro-batched or permuted -- are a couple of lookups and a subtraction per
    window.
    """

    def __init__(self, bounds: torch.Tensor, value: torch.Tensor):
        _validate(bounds, value)
        self.bounds = bounds
        self.value = value
        self.dtype = _work_dtype(bounds, value)
        self.prefix = prefix_integral(bounds, value)

    def read(
        self,
        span: torch.Tensor,
        end: torch.Tensor,
        *,
        max_alloc_bytes: int = MAX_ALLOC_BYTES,
        block_rows: int | None = None,
    ) -> torch.Tensor:
        return window_readings(
            self.bounds,
            self.value,
            span,
            end,
            prefix=self.prefix,
            max_alloc_bytes=max_alloc_bytes,
            block_rows=block_rows,
        )

    def read_microbatched(
        self,
        span: torch.Tensor,
        end: torch.Tensor,
        *,
        batch: int = 512,
        order: torch.Tensor | None = None,
        max_alloc_bytes: int = MAX_ALLOC_BYTES,
    ) -> torch.Tensor:
        """Read a request in micro-batches, then re-assemble by position.

        ``order`` optionally permutes the flattened ``(recording, window)``
        positions the micro-batches are drawn in; results are scattered back
        to the original request layout.  Each window is computed on its own,
        so this is bit-identical to :meth:`read`.
        """
        if span.dim() == 1:
            span = span.unsqueeze(1)
        if end.dim() == 1:
            end = end.unsqueeze(1)
        if span.shape != end.shape:
            raise ValueError(
                "span and end must have equal shape, got "
                f"{tuple(span.shape)} and {tuple(end.shape)}"
            )
        n, q = span.shape
        if n != self.bounds.shape[0]:
            raise ValueError(
                f"window batch {n} does not match {self.bounds.shape[0]} recordings"
            )
        total = n * q
        if order is None:
            order = torch.arange(total)
        order = order.to(torch.int64).reshape(-1)
        if order.numel() != total or torch.unique(order).numel() != total:
            raise ValueError("order must be a permutation of the window positions")

        lo = span.reshape(total)
        hi = end.reshape(total)
        out = torch.empty(total, dtype=self.dtype)
        # One micro-batch materialises [batch, w+1] model slices, so cap the
        # batch size by the allocation budget as well as by the caller's ask.
        w = self.bounds.shape[1] - 1
        cap = max(1, max_alloc_bytes // ((w + 1) * _element_bytes(self.dtype)))
        batch = max(1, min(int(batch), total, cap))
        for s in range(0, total, batch):
            e = min(total, s + batch)
            pos = order[s:e]
            rows = torch.div(pos, q, rounding_mode="floor")
            piece = _read_block(
                self.bounds.index_select(0, rows),
                self.value.index_select(0, rows),
                self.prefix.index_select(0, rows),
                lo[pos],
                hi[pos],
                self.dtype,
            )
            out[pos] = piece.reshape(-1)
        return out.reshape(n, q)


__all__ = [
    "MAX_ALLOC_BYTES",
    "WindowReader",
    "prefix_integral",
    "solve",
    "window_readings",
]
