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
    n = 50 if not tier else 12000
    a = rng.integers(-5, 6, n, dtype=np.int64) * np.ldexp(np.ones(n), -16)
    if tier:
        a[::4] = 2.0 ** 42
        a[2::4] = -2.0 ** 42
    bound = 10 * np.ldexp(1.0, -16)
    probes = np.arange(2, n, 4, dtype=int)

    def ref():
        with localcontext() as ctx:
            ctx.prec = 70
            s = Decimal(0)
            out = []
            remaining = iter(probes)
            j = next(remaining, -1)
            for i, x in enumerate(a):
                s += Decimal.from_float(float(x))
                if i == j:
                    out.append(float(s) >= bound)
                    j = next(remaining, -1)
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
