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
    n, q = (7, 17) if not tier else (250, 480)
    x = torch.randint(-45, 46, (n, q), generator=g)
    y = torch.randint(-45, 46, (n, q), generator=g)
    u = torch.randint(2, 9, (n,), generator=g)
    v = torch.randint(1, 8, (n,), generator=g)
    h = torch.randint(1, 4, (n,), generator=g)
    k = torch.randint(1, 4, (n,), generator=g)
    polygon = torch.stack([torch.zeros(n, 2, dtype=torch.long), torch.stack([h * u, h * v], 1), torch.stack([h * u - k * v, h * v + k * u], 1), torch.stack([-k * v, k * u], 1)], 1)
    polygon[::3] = polygon[::3].flip(1)
    x[:, :4] = polygon[:, :, 0]
    y[:, :4] = polygon[:, :, 1]

    def ref():
        out = []
        for a, b, P in zip(x.tolist(), y.tolist(), polygon.tolist()):
            result = []
            for X, Y in zip(a, b):
                signs = [(w - u) * (Y - v) - (z - v) * (X - u) for (u, v), (w, z) in zip(P, P[1:] + P[:1])]
                result.append(min(signs) >= 0 or max(signs) <= 0)
            out.append(result)
        return torch.tensor(out)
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
