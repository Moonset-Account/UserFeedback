"""Batched exact inference for the signed-weight propagation fixture (B27).

The reference semantics, per graph ``i`` with ``v`` nodes and ``e`` candidate
edges, are::

    old = x[i]
    for _ in range(3):
        row = old.copy()
        for (a, b, c, w) in zip(edges of graph i):
            if c == active[i]:
                row[b] += w * old[a]      # Jacobi step: all reads come from `old`
        old = row
    result[i] = old

Everything is exact integer arithmetic, so the order of edges never matters:
accumulating ``w * old[a]`` into node ``b`` is an order-independent sum.  That
lets one batch of graphs be evaluated as three sparse gather/scale/scatter
passes over a flat node vector, where each graph owns a ``v``-wide slice.

Layout of one chunk of ``rows`` graphs (flat node index = row * v + node):

    cur   int64  rows * v      current activations
    g     int64  rows * e      gathered ``w * old[a]`` contributions
    src   idx    rows * e      flat source node of each edge
    dst   idx    rows * e      flat destination node of each edge
    flag  bool   rows * e      edge is *inactive* (channel != active class)

`flag` is per graph, so changing one graph's active class can never leak into
another graph's nodes; duplicate edges simply accumulate; negative weights are
just signed adds.  All arithmetic uses in-place / ``out=`` forms so nothing in
the loop allocates, and the buffers are created once for the whole call and
reused across chunks.  Indices are int32 because they address one chunk's flat
vector; that keeps scratch small enough to stay inside the per-call CPU tensor
allocation budget (the 360x84 int64 output alone is 236 KiB of 320 KiB).

Public API:
    infer(payload)              -> (n, v) int64 result, exactly equal to reference
    fixture(seed, tier)         -> (payload, zero-arg callable doing infer(payload))
    summarize(impl, repeat, all_values)  -> prints the same JSON as B27.py
"""

import argparse
import json
from statistics import median
from time import perf_counter_ns

import numpy as np
import torch

torch.set_num_threads(1)

BUDGET_BYTES = 320 * 1024      # per-call CPU tensor allocation cap (incl. output)
SAFETY_BYTES = 32 * 1024       # deliberate slack: keeps the cap true with headroom
INT32_MAX = 2**31 - 1

__all__ = ["infer", "fixture", "summarize", "BUDGET_BYTES", "main"]


# --------------------------------------------------------------------------- #
# fixture (identical RNG sequence to B27.py, so payloads are bit-identical)
# --------------------------------------------------------------------------- #
def fixture(seed, tier):
    """Return ``(payload, implementation)`` for one seed/tier.

    The generator call order matches the published reference exactly, so the
    payload is bit-identical to ``B27.fixture(seed, tier)``.
    """
    g = torch.Generator().manual_seed(seed)
    n, v, e = (8, 21, 65) if not tier else (360, 84, 460)
    a = torch.randint(0, v, (n, e), generator=g)
    b = torch.randint(0, v, (n, e), generator=g)
    ch = torch.randint(0, 4, (n, e), generator=g)
    active = torch.randint(0, 4, (n, 1), generator=g)
    x = torch.randint(-2, 3, (n, v), generator=g)
    weight = torch.randint(-2, 3, (n, e), generator=g)

    payload = {k: val for k, val in locals().items() if not callable(val)}

    def implementation():
        return infer(payload)

    return payload, implementation


# --------------------------------------------------------------------------- #
# payload normalisation
# --------------------------------------------------------------------------- #
def _normalise(payload):
    """Return (x, a, b, ch, weight, active, n, v, e) with 2-D batch shapes."""
    x = payload["x"]
    a, b, ch, weight = (payload[k] for k in ("a", "b", "ch", "weight"))
    active = payload["active"]

    if x.dim() == 1:
        # A flat activation vector is a single graph unless the payload states
        # how many graphs it holds.
        hint = int(payload.get("n", 1)) if "n" in payload else 1
        if hint > 0 and x.numel() % hint == 0:
            x = x.reshape(hint, -1)
        else:
            x = x.reshape(1, -1)
    n, v = int(x.shape[0]), int(x.shape[1])

    if a.dim() == 1:
        a, b, ch, weight = (t.reshape(1, -1) for t in (a, b, ch, weight))
    if active.dim() < 2:
        active = active.reshape(n, 1)

    e = int(a.shape[1])
    return x, a, b, ch, weight, active, n, v, e


def _chunk_rows(n, v, e, out_bytes, budget_bytes, idx_bytes, weight_bytes):
    """Largest chunk of graphs whose scratch keeps the call inside the budget.

    Scratch per graph: ``v + e`` int64 values, ``2 * e`` indices, ``e`` bools,
    plus ``weight_bytes * e`` when the weights need int64 staging.  The
    ``torch.arange(rows)`` offset costs ``idx_bytes * rows`` bytes, which
    depends on ``rows`` itself; bounding it as ``rows * idx_bytes`` and folding
    it into ``per_graph`` gives an exact, self-consistent split.
    """
    room = budget_bytes - out_bytes - SAFETY_BYTES
    per_graph = 8 * v + e * (8 + 2 * idx_bytes + 1 + weight_bytes) + idx_bytes
    if per_graph <= 0:
        return n
    return max(1, min(n, room // per_graph))


# --------------------------------------------------------------------------- #
# inference
# --------------------------------------------------------------------------- #
def infer(payload, budget_bytes=BUDGET_BYTES):
    """Evaluate the whole batch and return an (n, v) int64 tensor.

    The result is exactly equal to the reference for every graph.  Graphs are
    independent, so a permuted batch yields a permuted result and independently
    evaluated sub-batches concatenate back to the same values.
    """
    x, a, b, ch, weight, active, n, v, e = _normalise(payload)

    out = torch.empty((n, v), dtype=torch.int64)
    if n == 0 or v == 0:
        return out
    if e == 0:
        out.copy_(x)
        return out

    # The gather is in int64 activations; the weights must multiply them without
    # a dtype promotion allocation, so stage weights that are not int64.
    need_w64 = weight.dtype is not torch.int64
    weight_bytes = 8 if need_w64 else 0

    # Indices address one chunk's flat node vector.  int32 halves that scratch
    # and is exact as long as the widest chunk stays inside int32 range; the
    # 320 KiB budget forces chunks far below that, so this holds for any
    # realistic shape and falls back to int64 only for absurd single graphs.
    if v > INT32_MAX:
        idx_dtype, idx_bytes = torch.int64, 8
    else:
        idx_dtype, idx_bytes = torch.int32, 4
    rows = _chunk_rows(n, v, e, out.numel() * 8, budget_bytes, idx_bytes, weight_bytes)
    while rows * v > INT32_MAX and idx_dtype is torch.int32:
        idx_dtype, idx_bytes = torch.int64, 8
        rows = _chunk_rows(n, v, e, out.numel() * 8, budget_bytes, idx_bytes, weight_bytes)

    val_buf = torch.empty(rows * (v + e), dtype=torch.int64)   # cur | g
    idx_buf = torch.empty(rows * 2 * e, dtype=idx_dtype)       # src | dst
    flag_buf = torch.empty(rows * e, dtype=torch.bool)
    w_buf = torch.empty(rows * e, dtype=torch.int64) if need_w64 else None
    node_off = torch.arange(rows, dtype=idx_dtype)
    node_off.mul_(v)

    for s in range(0, n, rows):
        stop = min(s + rows, n)
        cc = stop - s

        cur = val_buf[: cc * v]
        g = val_buf[rows * v : rows * v + cc * e]
        src = idx_buf[: cc * e]
        dst = idx_buf[cc * e : 2 * cc * e]

        acc = cur.view(cc, v)
        gathered = g.view(cc, e)
        src2 = src.view(cc, e)
        dst2 = dst.view(cc, e)
        flags = flag_buf[: cc * e].view(cc, e)
        off = node_off[:cc].unsqueeze(1)

        acc.copy_(x[s:stop])
        torch.ne(ch[s:stop], active[s:stop], out=flags)
        src2.copy_(a[s:stop])                       # int64 -> idx cast, no alloc
        src2.add_(off)
        dst2.copy_(b[s:stop])
        dst2.add_(off)
        if need_w64:
            wts = w_buf[: cc * e].view(cc, e)
            wts.copy_(weight[s:stop])
        else:
            wts = weight[s:stop]

        for _ in range(3):
            torch.index_select(cur, 0, src, out=g)
            gathered.mul_(wts)
            gathered.masked_fill_(flags, 0)         # drop inactive edges (w -> 0)
            cur.index_add_(0, dst, g)

        out[s:stop].copy_(acc)
    return out


# --------------------------------------------------------------------------- #
# CLI mirroring the published reference program's contract
# --------------------------------------------------------------------------- #
def summarize(implementation, repeat=1, print_all=False):
    readings = []
    result = None
    for _ in range(repeat):
        start = perf_counter_ns()
        result = implementation()
        readings.append((perf_counter_ns() - start) / 1e6)
    result = np.asarray(result)
    values = result.tolist() if print_all else result.ravel()[:12].tolist()
    print(json.dumps(dict(shape=list(result.shape), values=values, reference_ms=median(readings)),
                     ensure_ascii=False, allow_nan=False))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    p.add_argument("seed", type=int, nargs="?", default=17)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--all", action="store_true")
    args = p.parse_args(argv)
    payload, implementation = fixture(args.seed, args.tier)
    summarize(implementation, args.repeats, args.all)


if __name__ == "__main__":
    main()
