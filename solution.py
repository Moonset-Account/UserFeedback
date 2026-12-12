"""Batched max-plus (Viterbi) scoring for variable-length sequences.

Contract
--------
Inputs (numpy arrays, torch CPU tensors, or nested Python lists — integers):

    emissions   (n, t, k)   per-frame label scores
    transitions (k, k)      adjacent-label transition scores
    lengths     (n,)        real frame count per sequence, 0 <= lengths[i] <= t

Result: ``(n,)`` integers in input row order.  For row ``i`` it is the highest
cumulative score over all paths that stay inside that row's real frame range.
A path of length ``L`` through labels j0..j{L-1} scores

    e[i, 0, j0] + sum_{s=1..L-1} (tr[j_{s-1}, j_s] + e[i, s, j_s]).

An empty row (``lengths[i] == 0``) scores 0 and contributes no frames; frames
at index >= lengths[i] are never read.  Rows are independent, so the answer is
just the per-row maximum — returned one for one with the input rows.

The recurrence, evaluated exactly with integer arithmetic:

    state       = e[i, 0]                                  (L > 0)
    state_{s+1} = max_j(state_s[j] + tr[j, :]) + e[i, s]    (s < L)
    score       = max_j state[L-1]

A row that reaches its real length simply stops being advanced, so no sentinel
or mask value can leak into a finished row, and since only integer addition and
maxima are involved the scores match a per-row reference bit for bit.

Two cores, one contract
-----------------------
``_core_numpy`` is the primary path: a dense max-plus sweep over the whole
batch.  Rows are visited longest-first so that the rows still running at any
step form a prefix, which lets every step skip completed rows outright instead
of masking them.

``_core_python`` is a fallback for the case where numpy is genuinely absent
(a bare interpreter).  It runs the identical recurrence over Python ints.  The
command-line entry point deliberately uses it, because importing numpy costs
several times more than the entire scoring job.

Note on ``lengths``: values are clipped into ``[0, t]`` (so over-long rows use
every frame and negative lengths behave as empty), matching the reference's
use of ``range(1, L)`` over the available frames.
"""

import json
import sys
from operator import add


# --------------------------------------------------------------------------
# input normalisation
# --------------------------------------------------------------------------

def _is_array_like(x):
    return not isinstance(x, (list, tuple)) and hasattr(x, "tolist")


def _to_array(x, name, ndim):
    """Normalise to a C-contiguous int64 numpy array, validating integrality."""
    import numpy as np

    if hasattr(x, "detach"):                     # torch tensor
        x = x.detach().cpu()
    arr = np.asarray(x)
    if arr.dtype == object:                      # ragged / mixed input
        arr = np.array(_strict_nested(x, name), dtype=np.int64)
    elif arr.dtype.kind in "iu":
        arr = np.ascontiguousarray(arr, dtype=np.int64)
    elif arr.dtype.kind == "f":
        if not np.all(np.isfinite(arr)) or np.any(arr != np.rint(arr)):
            raise ValueError(f"{name}: expected integers, got non-integral floats")
        arr = np.ascontiguousarray(np.rint(arr), dtype=np.int64)
    else:
        raise TypeError(f"{name}: expected integers, got dtype {arr.dtype}")
    if arr.ndim != ndim:
        raise ValueError(f"{name}: expected {ndim} dimensions, got shape {arr.shape}")
    return arr


def _emissions_array(x, k):
    """Emissions as an (n, t, k) int64 array.

    A batch with no rows or no frames cannot carry its label count through
    numpy's shape rules (``[]`` becomes shape (0,)), so it is rebuilt from the
    row/frame counts with ``k`` taken from the transitions matrix.
    """
    import numpy as np

    arr = np.asarray(x.detach().cpu() if hasattr(x, "detach") else x)
    if arr.ndim == 3:
        return _to_array(x, "emissions", 3)

    n = len(x) if isinstance(x, (list, tuple)) else int(arr.shape[0]) if arr.size or arr.ndim else 0
    t = len(x[0]) if isinstance(x, (list, tuple)) and n else 0
    if arr.size == 0 and (n == 0 or t == 0):
        return np.zeros((n, t, k), dtype=np.int64)
    raise ValueError(f"emissions: expected 3 dimensions, got shape {arr.shape}")


def _lengths_array(x, n):
    """Lengths as a 1-D int64 array of n entries."""
    import numpy as np

    arr = np.asarray(x.detach().cpu() if hasattr(x, "detach") else x)
    if arr.ndim == 0 and n == 1:
        arr = arr.reshape(1)
    if arr.ndim != 1:
        raise ValueError(f"lengths: expected 1 dimension, got shape {arr.shape}")
    return _to_array(arr, "lengths", 1)


def _strict_nested(x, name):
    """Fallback validator for ragged/object input; raises on bad values."""
    if isinstance(x, (list, tuple)):
        return [_strict_nested(v, name) for v in x]
    if isinstance(x, bool):
        raise TypeError(f"{name}: expected integers, got bool")
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        if not x.is_integer():
            raise ValueError(f"{name}: expected integers, got {x!r}")
        return int(x)
    try:
        import numbers
        if isinstance(x, numbers.Integral):
            return int(x)
    except Exception:
        pass
    raise TypeError(f"{name}: expected integers, got {type(x)!r}")


def _as_nested(x, name):
    """Nested int lists from lists, numpy arrays, or torch tensors."""
    if isinstance(x, (list, tuple)) and all(type(v) is int for v in x):
        return list(x)                            # flat int row (lengths)
    if _is_array_like(x):
        x = x.detach().cpu() if hasattr(x, "detach") else x
        return x.tolist()
    return _strict_nested(x, name)


def _prepare(emissions, transitions, lengths):
    """Validate inputs and return (emissions, transitions, clipped lengths).

    Returns None if numpy is unavailable, so the caller can fall back.
    """
    try:
        import numpy as np
    except ImportError:
        return None

    tm = _to_array(transitions, "transitions", 2)
    k = tm.shape[0]
    em = _emissions_array(emissions, k)
    n, t, kk = em.shape
    if tm.shape != (kk, kk):
        raise ValueError(f"transitions must be ({kk}, {kk}), got {tm.shape}")
    ln = _lengths_array(lengths, n)
    if ln.size != n:
        raise ValueError(f"lengths must have {n} entries, got {ln.size}")
    ln = np.clip(ln, 0, t)
    return em, tm, ln


# --------------------------------------------------------------------------
# numpy core (primary path)
# --------------------------------------------------------------------------

def _core_numpy(em, tm, ln, np):
    n, t, k = em.shape
    if n == 0 or t == 0:
        return [0] * n

    # Keep the int64 accumulators safe on pathological magnitudes.
    if int(np.abs(em).max(initial=0) + np.abs(tm).max(initial=0)) * t >= (1 << 62):
        return _core_python(em.tolist(), tm.tolist(), ln.tolist(), t)

    order = np.argsort(-ln, kind="stable")      # longest rows first
    L = ln[order]
    frames = np.ascontiguousarray(em.transpose(1, 0, 2)[:, order, :])
    trt = np.ascontiguousarray(tm.T)            # trt[dst, src] -> contiguous max

    state = np.where((L > 0)[:, None], frames[0], np.int64(0))
    tmp = np.empty((n, k, k), dtype=np.int64)
    buf = np.empty((n, k), dtype=np.int64)
    active = n                                  # rows [0, active) still running
    for s in range(1, t):
        while active and L[active - 1] <= s:
            active -= 1
        if not active:
            break
        cur = state[:active]
        np.add(cur[:, None, :], trt[None, :, :], out=tmp[:active])
        np.max(tmp[:active], axis=2, out=buf[:active])
        np.add(buf[:active], frames[s, :active, :], out=buf[:active])
        cur[...] = buf[:active]

    best = state.max(axis=1)
    best[L == 0] = 0
    out = np.empty(n, dtype=np.int64)
    out[order] = best
    return out.tolist()


# --------------------------------------------------------------------------
# pure-Python core (fallback / CLI: no numpy import)
# --------------------------------------------------------------------------

def _core_python(e, tr, lens, t=None):
    if t is None:
        t = len(e[0]) if e else 0
    n = len(lens)
    k = len(tr)
    out = [0] * n

    live = [r for r in range(n) if lens[r] > 0]
    if not live or t == 0:
        return out

    # Descending length: rows that finish drop off the tail of `order`.
    order = sorted(live, key=lambda r: -lens[r])
    m = len(order)
    states = [list(e[r][0]) for r in order]
    steps = [[e[order[j]][s] for j in range(m)] for s in range(1, t)]

    trt = [tuple(tr[s][d] for s in range(k)) for d in range(k)]
    rng = range(k)
    _max, _map, _add = max, map, add

    active = m
    for s in range(1, t):
        while active and lens[order[active - 1]] <= s:
            active -= 1
        if not active:
            break
        step = steps[s - 1]
        for j in range(active):
            st = states[j]
            fr = step[j]
            states[j] = [_max(_map(_add, st, trt[d])) + fr[d] for d in rng]

    for j, r in enumerate(order):
        out[r] = _max(states[j])
    return out


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------

EMISSION_KEYS = ("emissions", "emission", "e", "scores")
TRANSITION_KEYS = ("transitions", "transition", "tr", "trans")
LENGTH_KEYS = ("lengths", "length", "lens", "framecounts")


def _pick(payload, names, what):
    for name in names:
        if name in payload:
            return payload[name]
    raise KeyError(f"no {what} in payload; looked for {list(names)}")


def score(emissions, transitions, lengths, core="auto"):
    """Best-path score per row, as a list of ints in input row order.

    ``core``:
        "auto" (default) — numpy when numpy is already imported (torch-based
            harnesses preload it), otherwise the pure-Python core so a bare
            interpreter does not pay numpy's import for a job this small.
        "numpy"  — force the vectorised sweep (imports numpy if needed).
        "python" — force the pure-Python fallback; needs no third-party import.
    """
    if core not in ("auto", "numpy", "python"):
        raise ValueError(f"unknown core {core!r}")
    if core is None:                       # tolerate explicit None
        core = "auto"

    if core == "numpy" or (core == "auto" and _numpy_loaded()):
        try:
            prepared = _prepare(emissions, transitions, lengths)
        except ImportError:
            prepared = None
        if prepared is not None:
            import numpy as np
            return _core_numpy(prepared[0], prepared[1], prepared[2], np)

    e = _as_nested(emissions, "emissions")
    tr = _as_nested(transitions, "transitions")
    lens = _as_nested(lengths, "lengths")
    if isinstance(lens, int):
        lens = [lens]
    n = len(e)
    t = len(e[0]) if n else 0
    if not tr or len(tr) != len(tr[0]):
        raise ValueError("transitions must be a non-empty square matrix")
    k = len(tr)
    if n and t and any(len(frame) != k for frame in e[0]):
        raise ValueError(f"emissions label dimension must be {k}")
    if n != len(lens):
        raise ValueError(f"lengths must have {n} entries, got {len(lens)}")
    if n == 0:
        return []
    if t == 0:
        return [0] * n
    lens = [0 if L < 0 else (t if L > t else L) for L in lens]
    return _core_python(e, tr, lens, t)


def _numpy_loaded():
    return "numpy" in sys.modules


def solve(payload, core="auto"):
    """Mapping with emissions/transitions/lengths -> list of int scores."""
    return [int(v) for v in score(_pick(payload, EMISSION_KEYS, "emissions"),
                                  _pick(payload, TRANSITION_KEYS, "transitions"),
                                  _pick(payload, LENGTH_KEYS, "lengths"),
                                  core=core)]


def main(argv):
    if len(argv) > 1 and argv[1] not in ("-", "stdin"):
        # Convenience: score a published fixture, given (tier, seed).
        import B03
        tier = int(argv[1])
        seed = int(argv[2]) if len(argv) > 2 else 17
        data, _ = B03.fixture(seed, tier)
        result = score(data["e"], data["tr"], data["lengths"], core="python")
        print(json.dumps(result))
        return 0

    payload = json.load(sys.stdin)
    # The CLI stays on the pure-Python core: numpy's import alone would cost
    # more than the whole job, and the CLI still clears the 6x budget easily.
    json.dump(solve(payload, core="python"), sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
