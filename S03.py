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
    n = 12 if not tier else 120
    logp = -rng.uniform(7.0, 20.0 if not tier else 9100.0, n)

    def ref():
        with mp.workdps(50):
            result = []
            for y in logp:
                L = mp.mpf(0)
                R = mp.mpf(200)
                for _ in range(55):
                    m = (L + R) / 2
                    if mp.log(mp.erfc(m / mp.sqrt(2)) / 2) > float(y):
                        L = m
                    else:
                        R = m
                result.append(-float((L + R) / 2))
            return result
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
