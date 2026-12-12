"""Per-group maximum-weight partial assignment.

Each of the ``n`` groups in a batch is described by

``values``  -- integer candidate-pair scores of shape ``(n, k, k)``;
``mask``    -- boolean matchability of shape ``(n, k, k)``;
``want``    -- how many leading prediction rows of that group are real.

Every prediction row and every reference column may be used at most once,
pairing is optional (an unpaired item contributes 0) and a forbidden pair
(``mask`` false) can never contribute.  The result is the largest attainable
integer total for each group.

The reference implementation solves this with a slow per-group subset DP over
columns.  The same recurrence is vectorised here over the whole batch: a
column-subset bitmask state ``dp[group, used_columns]`` is advanced one
prediction row at a time, where "skip the row" is the implicit identity
transition.  All arithmetic is exact integer (never floating point), so mixed
negative scores and forbidden pairs are handled exactly like the reference.
"""

from __future__ import annotations

import numpy as np

_NEG = np.int64(-1_000_000_000)


def _subset_indices(k: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """For every column ``j`` return (src, dst) state indices for one row.

    ``src`` enumerates the subsets that do not contain bit ``j`` and ``dst``
    is ``src`` with that bit set, i.e. every legal "use column j" transition.
    """
    size = 1 << k
    idx = np.arange(size, dtype=np.intp)
    out = []
    for j in range(k):
        bit = 1 << j
        src = idx[(idx & bit) == 0]
        out.append((src, src | bit))
    return out


def solve(values, mask, want) -> np.ndarray:
    values = np.asarray(values)
    mask = np.asarray(mask, dtype=bool)
    want = np.asarray(want)
    n, k, _ = values.shape

    # Only the first ``want`` rows of a group are real predictions.
    row_ok = np.arange(k, dtype=np.intp)[None, :, None] < want[:, None, None]
    allowed = mask & row_ok
    weights = np.where(allowed, values, 0).astype(np.int64, copy=False)

    transitions = _subset_indices(k)
    size = 1 << k
    dp = np.full((n, size), _NEG, dtype=np.int64)
    dp[:, 0] = 0

    for i in range(k):
        # ``prev`` fixes the state *before* row i is processed, so a single
        # row can never be used for two different columns.
        prev = dp.copy()
        for j, (src, dst) in enumerate(transitions):
            cand = prev[:, src] + weights[:, i, j][:, None]
            # Fancy-indexed ``dp[:, dst]`` is a copy, so ``out=`` would be a
            # no-op; assign back through the same fancy index instead.
            dp[:, dst] = np.maximum(dp[:, dst], cand)
    return dp.max(axis=1)
