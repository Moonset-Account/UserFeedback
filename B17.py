import argparse
import json
import math
import itertools
import warnings
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from statistics import median
from pathlib import Path
from time import perf_counter_ns

import numpy as np
import torch
import torch.nn.functional as F

torch.set_num_threads(1)

def gen(seed):
    return torch.Generator().manual_seed(seed)


def fixture(seed, tier):
    g = gen(seed)
    n, m = (7, 7) if not tier else (270, 30)
    C = torch.rand((n, m, m), generator=g, dtype=torch.double) * 6
    A = torch.rand((n, m), generator=g, dtype=torch.double)
    B = torch.rand((n, m), generator=g, dtype=torch.double)
    A[A < 0.18] = 0.0
    B[B < 0.18] = 0.0
    A[:, 0] += 0.1
    B[:, 0] += 0.1
    A /= A.sum(1, keepdim=True)
    B /= B.sum(1, keepdim=True)

    def ref():
        scores = []
        for c, x, y in zip(C, A, B):
            a = torch.exp(-c)
            u = torch.ones_like(x)
            v = torch.ones_like(y)
            for _ in range(28):
                u = torch.where(x > 0, x / (a @ v), 0.0)
                v = torch.where(y > 0, y / (a.T @ u), 0.0)
            scores.append((a * u[:, None] * v[None, :] * c).sum())
        return torch.stack(scores)
    return ({k: v for k, v in locals().items() if not callable(v)}, ref)

def summarize(reference, repeat=1, print_all=False):
    readings = []
    for _ in range(repeat):
        start = perf_counter_ns()
        result = reference()
        readings.append((perf_counter_ns() - start) / 1e6)
    result = np.asarray(result)
    values = result.tolist() if print_all else result.ravel()[:12].tolist()
    print(json.dumps(dict(shape=list(result.shape), values=values, reference_ms=median(readings)),
                     ensure_ascii=False, allow_nan=False))

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    p.add_argument("seed", type=int, nargs="?", default=17)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--all", action="store_true")
    args = p.parse_args()
    _, reference = fixture(args.seed, args.tier)
    summarize(reference, args.repeats, args.all)
