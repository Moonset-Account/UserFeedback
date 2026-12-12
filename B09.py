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
    n, w, k = (7, 8, 3) if not tier else (325, 32, 5)
    A = torch.randint(-12, 13, (n, w, k), generator=g).double()
    A[::5, :, -1] = A[::5, :, 0]
    if tier:
        A[1::5, :, -1] = A[1::5, :, 0] + A[1::5, :, 1] * 0.0001 + torch.randn(A[1::5, :, 0].shape, generator=g, dtype=torch.double) * 4e-05
    Y = torch.randn((n, w), generator=g, dtype=torch.double)
    valid = torch.rand((n, w), generator=g) > 0.23
    valid[1::9, 1:] = False

    def ref():
        return torch.stack([torch.linalg.pinv(a[m], rtol=1e-09) @ y[m] for a, y, m in zip(A, Y, valid)])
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
