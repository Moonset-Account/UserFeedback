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
from scipy import special, stats
import mpmath as mp


def fixture(rng, tier):
    n = 30 if not tier else 70000
    start = 2.0 ** 48 if tier else 0.0
    ratios = rng.integers(-1, 513, n) / 16.0
    values = start + ratios
    edges = start + np.arange(129, dtype=float) / 4.0
    if tier:
        values[::9] = np.nextafter(values[::9], -np.inf)

    def ref():
        out = [0] * 128
        for x in values:
            from bisect import bisect_right
            j = 128 - 1 if x == edges[-1] else bisect_right(edges, x) - 1
            if 0 <= j < 128:
                out[j] += 1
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
    _, reference = fixture(np.random.default_rng(args.seed), args.tier)
    summarize(reference, args.repeats, args.all)
