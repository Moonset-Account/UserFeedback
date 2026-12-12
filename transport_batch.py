"""Batched transport scoring for the B17 task.

The published reference ``B17.py`` scores a batch of cost matrices one at a
time.  For every matrix it builds ``a = exp(-C)`` and runs exactly 28
masked Sinkhorn updates

    u = where(x > 0, x / (a @ v), 0)
    v = where(y > 0, y / (a.T @ u), 0)

and finally reads ``(a * u[:, None] * v[None, :] * C).sum()``.

``batch_transport_scores`` executes the identical recurrence, but evaluates
all matrices of the batch simultaneously with batched matrix multiplies and
elementwise kernels.  The zero-mask semantics are preserved verbatim:
entries whose marginal share is exactly zero never receive any mass (the
``where`` selection is identical to the reference).  All arithmetic is
float64 on CPU, matching the reference fixture dtype.
"""

from __future__ import annotations

import torch

DEFAULT_ROUNDS = 28

__all__ = [
    "batch_sinkhorn_states",
    "batch_transport_scores",
    "batch_scores",
    "solve",
    "sequential_reference_scores",
]


def _as_float64_cpu(t: torch.Tensor) -> torch.Tensor:
    if not isinstance(t, torch.Tensor):
        t = torch.as_tensor(t)
    if t.device.type != "cpu":
        t = t.detach().to("cpu")
    if t.dtype != torch.float64:
        t = t.to(torch.float64)
    return t


def _validate_shapes(C: torch.Tensor, A: torch.Tensor, B: torch.Tensor) -> tuple[int, int]:
    if C.dim() != 3:
        raise ValueError(f"C must be 3-D (N, m, m), got shape {tuple(C.shape)}")
    n, m, m2 = C.shape
    if m != m2:
        raise ValueError(f"C must contain square matrices, got {m}x{m2}")
    if A.shape != (n, m):
        raise ValueError(f"A must have shape {(n, m)}, got {tuple(A.shape)}")
    if B.shape != (n, m):
        raise ValueError(f"B must have shape {(n, m)}, got {tuple(B.shape)}")
    return n, m


def batch_sinkhorn_states(
    C: torch.Tensor,
    A: torch.Tensor,
    B: torch.Tensor,
    rounds: int = DEFAULT_ROUNDS,
):
    """Run the masked recurrence and return ``(a, u, v)`` after ``rounds``.

    This is the vectorized twin of the loop inside ``B17.fixture``'s
    ``ref``.  The returned ``u``/``v`` are exactly zero wherever the
    corresponding marginal share is zero.
    """
    if rounds < 0:
        raise ValueError(f"rounds must be non-negative, got {rounds}")

    C = _as_float64_cpu(C)
    A = _as_float64_cpu(A)
    B = _as_float64_cpu(B)
    n, m = _validate_shapes(C, A, B)

    # exp(-C) is the Gibbs kernel; strictly positive for finite costs, so
    # denominators on supported coordinates stay positive.
    a = torch.exp(-C)

    u = torch.ones((n, m), dtype=torch.float64, device=C.device)
    v = torch.ones((n, m), dtype=torch.float64, device=C.device)
    zero = torch.zeros((), dtype=torch.float64, device=C.device)

    for _ in range(rounds):
        # u update uses the current v (same ordering as the reference).
        av = torch.bmm(a, v.unsqueeze(2)).squeeze(2)
        u = torch.where(A > 0, A / av, zero)

        # v update uses the freshly updated u.
        atu = torch.bmm(a.transpose(1, 2), u.unsqueeze(2)).squeeze(2)
        v = torch.where(B > 0, B / atu, zero)

    return a, u, v


def batch_transport_scores(
    C: torch.Tensor,
    A: torch.Tensor,
    B: torch.Tensor,
    rounds: int = DEFAULT_ROUNDS,
) -> torch.Tensor:
    """Score a whole batch of transport instances in one vectorized pass.

    Parameters
    ----------
    C:
        ``(N, m, m)`` cost matrices.
    A, B:
        ``(N, m)`` left/right normalized marginal shares.  Rows normally
        sum to 1; individual entries may be exactly zero.  Positive entries
        define the only support that may carry mass.
    rounds:
        Number of alternating updates before the score is read.  The
        published task fixes this at 28.

    Returns
    -------
    torch.Tensor
        ``(N,)`` float64 transport scores, elementwise matching the
        per-matrix reference recurrence.
    """
    a, u, v = batch_sinkhorn_states(C, A, B, rounds=rounds)
    # Mirror the reference's ``a * u[:, None] * v[None, :]``: u scales
    # matrix rows (axis 1), v scales matrix columns (axis 2).
    plan = a * u.unsqueeze(2) * v.unsqueeze(1)
    return (plan * C).sum(dim=(1, 2))


def sequential_reference_scores(
    C: torch.Tensor,
    A: torch.Tensor,
    B: torch.Tensor,
    rounds: int = DEFAULT_ROUNDS,
) -> torch.Tensor:
    """Straight per-matrix transcription of ``B17.fixture``'s ``ref``.

    Provided as the independent slow oracle for arbitrary inputs (the
    published closure only exists inside ``B17.fixture``).
    """
    C = _as_float64_cpu(C)
    A = _as_float64_cpu(A)
    B = _as_float64_cpu(B)
    _validate_shapes(C, A, B)
    scores = []
    for c, x, y in zip(C, A, B):
        a = torch.exp(-c)
        u = torch.ones_like(x)
        v = torch.ones_like(y)
        for _ in range(rounds):
            u = torch.where(x > 0, x / (a @ v), 0.0)
            v = torch.where(y > 0, y / (a.T @ u), 0.0)
        scores.append((a * u[:, None] * v[None, :] * c).sum())
    return torch.stack(scores)


# Convenience aliases for harnesses that expect a conventional entry name.
batch_scores = batch_transport_scores
solve = batch_transport_scores
