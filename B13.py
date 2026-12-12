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
    n, m, t = (6, 45, 12) if not tier else (270, 180, 40)
    data = torch.randint(-60, 61, (n, m), generator=g).double()
    lengths = torch.randint(0, m + 1, (n,), generator=g)
    window = torch.hann_window(t, periodic=False, dtype=torch.double)
    step = t // 3

    def ref():
        out = torch.zeros((n, m // step + 1, t // 2 + 1), dtype=torch.double)
        for i, x in enumerate(data):
            for j in range(int((lengths[i] + step - 1) // step)):
                start = j * step - t // 2
                loc = torch.arange(start, start + t)
                v = torch.where((loc >= 0) & (loc < lengths[i]), x[loc.clamp(0, m - 1)], 0.0)
                spec = torch.fft.rfft(v * window)
                out[i, j] = spec.real.square() + spec.imag.square()
        return out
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
