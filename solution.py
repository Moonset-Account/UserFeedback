"""Ring-sensor bilinear readout: batched implementation.

The reference in B05.py processes every image in a Python loop and performs
the four bilinear corner lookups independently per image.  This module
reproduces exactly the same floating point arithmetic but runs the whole
batch (n images, q quarter-pixel coordinates each) in vectorised tensor ops.

Semantics mirrored from B05.fixture(...).get(...):
  * horizontal axis wraps around (ring seam), vertical axis is clamped;
  * invalid/missing pixels contribute neither value nor weight;
  * when no corner of a query point is valid, the readout is exactly 0.0;
  * every value/weight is float64, so identical operation ordering yields
    bit-for-bit identical results to the per-image reference.

Single CPU thread is enforced.  The largest tensor ever allocated is the
(n, q) float64 output: at n=230, q=195 that is 350.4 KiB (< 384 KiB).
"""

import torch

torch.set_num_threads(1)

_CORNERS = ((0, 0), (1, 0), (0, 1), (1, 1))
_ALLOC_LIMIT_BYTES = 384 * 1024


def ring_bilinear_batch(img, valid, x, y):
    """Batched equivalent of B05.py's per-image ``get`` (with ``wrap=True``).

    Parameters
    ----------
    img : tensor of shape (n, h, w), integer or float
    valid : BoolTensor of shape (n, h, w)
    x, y : LongTensors of shape (n, q), quarter-pixel coordinates.

    Returns
    -------
    DoubleTensor of shape (n, q).
    """
    n, h, w = img.shape
    b = h
    c = w

    # Accumulators and reusable scratch buffers, each at most one (n, q)
    # tensor = 350.4 KiB at the production size.
    total = torch.zeros_like(x, dtype=torch.float64)
    mass = torch.zeros_like(total)
    term = torch.empty_like(total)
    wterm = torch.empty_like(total)
    zero = torch.zeros((), dtype=torch.float64)

    rx = x % 4
    ry = y % 4
    base_k = x // 4
    base_l = y // 4
    row_idx = torch.arange(n, device=x.device).unsqueeze(1).expand_as(x)

    flat_img = img.reshape(-1)
    flat_valid = valid.reshape(-1)

    for i, j in _CORNERS:
        # Neighbour pixel indices, identical arithmetic to the reference.
        k = base_k + i
        l = base_l + j

        # Horizontal wrap; vertical clamp to valid array bounds.
        col = k % c
        l_clamped = l.clamp(0, b - 1)

        # Linear index into the flattened (n, h, w) arrays.
        lin = row_idx * (b * c) + l_clamped * c + col

        # Vertical in-range check plus the missing-pixel mask.
        ok = (l >= 0) & (l < b) & flat_valid[lin]

        # Gather then convert: converting the whole image up front would be a
        # 1.6 MiB allocation; a gathered (n, q) tensor stays under 384 KiB.
        vals = flat_img[lin].to(torch.float64)

        # Integer weights 0..16 (int64, like the reference), promoted on mul.
        wx = rx if i else 4 - rx
        wy = ry if j else 4 - ry
        weight = wx * wy

        # term = where(ok, weight * vals, 0); total += term  (same order as
        # the reference: total + where(ok, weight * img, 0)).
        vals.mul_(weight)
        torch.where(ok, vals, zero, out=term)
        total.add_(term)

        # mass += where(ok, weight, 0)
        torch.where(ok, weight, zero, out=wterm)
        mass.add_(wterm)

    return torch.where(mass > 0, total / mass, zero)


def solve(fixture_dict):
    """Run the batched readout on a fixture dict as produced by B05.fixture."""
    return ring_bilinear_batch(
        fixture_dict["img"],
        fixture_dict["valid"],
        fixture_dict["x"],
        fixture_dict["y"],
    )
