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
    n, h, w, q = (5, 9, 13, 6) if not tier else (230, 19, 47, 195)
    img = torch.randint(-60, 60, (n, h, w), generator=g).double()
    valid = torch.rand((n, h, w), generator=g) > 0.31
    x = torch.randint(-3 * w * 4, 3 * w * 4, (n, q), generator=g)
    y = torch.randint(-4, 4 * h + 4, (n, q), generator=g)

    def get(a, b, c, p, xx, yy, wrap):
        total = torch.zeros_like(xx, dtype=torch.float64)
        mass = torch.zeros_like(total)
        for i, j in ((0, 0), (1, 0), (0, 1), (1, 1)):
            k = xx // 4 + i
            l = yy // 4 + j
            weight = (xx % 4 if i else 4 - xx % 4) * (yy % 4 if j else 4 - yy % 4)
            col = k % c if wrap else k.clamp(0, c - 1)
            ok = (l >= 0) & (l < b) & p[a, l.clamp(0, b - 1), col]
            total += torch.where(ok, weight * img[a, l.clamp(0, b - 1), col], 0)
            mass += torch.where(ok, weight, 0)
        return torch.where(mass > 0, total / mass, 0.0)

    def ref():
        return torch.stack([get(i, h, w, valid, x[i], y[i], True) for i in range(n)])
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
