"""Fast leave-one-out nearest class-centroid classifier.

Mirrors B29.reference exactly:
  * for every live sample j, every class c is scored on the remaining live
    members of that class (sample j itself removed);
  * a class whose only member is j (singleton under leave-one-out) is not a
    valid candidate;
  * score = |sum_c - n_c * x_j|^2 / n_c^2, compared as exact rational numbers
    via integer cross multiplication (equivalent to fractions.Fraction);
  * ties resolve to the smallest class id;
  * dead (missing) samples and samples with no candidate class return -1.

All arithmetic is int64 and fully vectorized over (tasks, samples, classes);
the per-task/per-sample Python loops in the reference are eliminated.
"""
import torch

# The timing contract is measured CPU single-threaded.
torch.set_num_threads(1)


def predict(x, labels, live, n_classes=8):
    """Return predicted class id per sample, shape labels.shape, dtype long.

    x:      (T, N, D) integer embeddings
    labels: (T, N)    class ids in [0, n_classes)
    live:   (T, N)    boolean availability mask
    """
    x = x.to(torch.long)
    labels = labels.to(torch.long)
    live_b = live.to(torch.bool)
    live_l = live_b.to(torch.long)
    T, N, D = x.shape

    # One-hot membership restricted to live samples: (T, N, C).
    onehot = torch.zeros(T, N, n_classes, dtype=torch.long, device=x.device)
    onehot.scatter_(2, labels.unsqueeze(-1), 1)
    onehot *= live_l.unsqueeze(-1)

    # Per-task, per-class live counts and embedding sums.
    counts = onehot.sum(dim=1)                                  # (T, C)
    x_live = x * live_l.unsqueeze(-1)                           # (T, N, D)
    sums = onehot.transpose(1, 2).matmul(x_live)               # (T, C, D)

    # Leave-one-out statistics for every (task, sample, class).
    is_own = onehot                                             # (T, N, C)
    n_loo = counts.unsqueeze(1) - is_own                        # (T, N, C)
    s_loo = sums.unsqueeze(1) - is_own.unsqueeze(-1) * x.unsqueeze(2)
    diff = s_loo - n_loo.unsqueeze(-1) * x.unsqueeze(2)         # (T,N,C,D)
    d2 = (diff * diff).sum(dim=-1)                              # (T, N, C)
    n2 = n_loo * n_loo
    valid = n_loo > 0

    # Exact argmin of d2/n2. Classes are scanned in ascending order and the
    # best entry is replaced only on a strictly smaller fraction, so equal
    # fractions keep the smaller class id.
    have = torch.zeros(T, N, dtype=torch.bool, device=x.device)
    best_d2 = torch.zeros(T, N, dtype=torch.long, device=x.device)
    best_n2 = torch.ones(T, N, dtype=torch.long, device=x.device)
    best_c = torch.full((T, N), -1, dtype=torch.long, device=x.device)

    for c in range(n_classes):
        v = valid[:, :, c]
        d2_c = d2[:, :, c]
        n2_c = n2[:, :, c]
        first = v & ~have
        # d2_c/n2_c < best_d2/best_n2  <=>  d2_c*best_n2 < best_d2*n2_c
        better = v & have & (d2_c * best_n2 < best_d2 * n2_c)
        upd = first | better
        best_d2 = torch.where(upd, d2_c, best_d2)
        best_n2 = torch.where(upd, n2_c, best_n2)
        best_c = torch.where(upd, torch.full_like(best_c, c), best_c)
        have |= v

    minus_one = torch.full_like(best_c, -1)
    return torch.where(have & live_b, best_c, minus_one)
