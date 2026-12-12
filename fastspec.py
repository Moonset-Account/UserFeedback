"""Vectorized single-sided power spectra centered on sample positions.

Public reference material (``B13.py``) computes, for every record ``i`` and
window index ``j`` with center ``c = j * step`` and half width ``h = t // 2``::

    loc = [c - h, ..., c - h + t - 1]
    v   = x[loc] where 0 <= loc < lengths[i], else 0
    P   = |rfft(v * hann)[k]|^2

Rows whose center lies outside the record's true length are all zero.  Values
stored in the trailing (padding) region of ``data`` are never read because the
mask uses the true length, not the matrix width.

The implementation below performs the same arithmetic in a single batched
``rfft``.  All records share the same window offsets, so gathering, masking and
transforming can be done for the whole ``(n, J, t)`` block at once.
"""

from __future__ import annotations

import torch


def _prepare(data, lengths):
    data = torch.as_tensor(data)
    lengths = torch.as_tensor(lengths).reshape(-1).to(torch.long)
    if data.dim() != 2:
        raise ValueError(f"data must be 2-D (n, m), got shape {tuple(data.shape)}")
    n = data.shape[0]
    if lengths.numel() != n:
        raise ValueError(
            f"lengths must have one entry per record ({n}), got {lengths.numel()}"
        )
    if not data.is_floating_point():
        data = data.to(torch.float64)
    return data, lengths


def power_spectrum(data, lengths, window, step):
    """Return the ``(n, m // step + 1, t // 2 + 1)`` power spectrum array.

    Parameters mirror the reference fixture: ``data`` is ``(n, m)``,
    ``lengths`` is ``(n,)`` with values in ``[0, m]``, ``window`` has length
    ``t`` and ``step`` is the center spacing.
    """
    data, lengths = _prepare(data, lengths)
    window = torch.as_tensor(window)
    if window.numel() == 0:
        raise ValueError("window must be non-empty")
    if step <= 0:
        raise ValueError(f"step must be positive, got {step}")

    n, m = data.shape
    t = window.numel()
    n_bins = t // 2 + 1
    n_rows = m // step + 1

    if m == 0 or n == 0:
        return data.new_zeros((n, n_rows, n_bins))

    device = data.device
    half = t // 2

    # Window offsets for every row: row j covers samples [j*step - half, ...).
    centers = torch.arange(n_rows, device=device) * step
    offsets = torch.arange(t, device=device) - half
    positions = centers[:, None] + offsets[None, :]          # (J, t)

    # Gather with clamped indices; the mask below removes everything outside
    # the true record length, so the clamped (padding) values never contribute.
    flat_positions = positions.reshape(-1).clamp(0, m - 1)
    values = data[:, flat_positions].reshape(n, n_rows, t)

    in_range = (positions[None, :, :] >= 0) & (
        positions[None, :, :] < lengths[:, None, None]
    )
    values = values * in_range.to(data.dtype)

    spectrum = torch.fft.rfft(values * window.to(data.dtype), dim=-1)
    power = spectrum.real.square() + spectrum.imag.square()

    # A row whose center is not inside the true range is entirely zero.
    row_valid = centers[None, :] < lengths[:, None]
    return power * row_valid[..., None].to(power.dtype)


__all__ = ["power_spectrum"]
