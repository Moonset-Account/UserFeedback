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
    from scipy.optimize import linear_sum_assignment
    g = gen(seed)
    n, k = (8, 5) if not tier else (275, 7)
    values = torch.randint(-30, 140, (n, k, k), generator=g).numpy()
    mask = torch.rand(n, k, k, generator=g).numpy() > 0.2
    want = torch.randint(1, k + 1, (n,), generator=g).numpy()

    def ref():
        scores = []
        for a, m, p in zip(values, mask, want):
            d = {0: 0}
            for i in range(p):
                new = d.copy()
                for old, t in d.items():
                    for j in range(k):
                        if m[i, j] and (not old & 1 << j):
                            key = old | 1 << j
                            new[key] = max(new.get(key, -1000000), t + int(a[i, j]))
                d = new
            scores.append(max(d.values()))
        return torch.tensor(scores)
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
