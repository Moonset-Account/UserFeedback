"""Developer scratch harness: random 14-column round-trip and timing checks.

Run: ``python3 -I dev/smoke.py`` (not part of the unit suite).
"""

import random
import sys
import time

sys.path.insert(0, ".")
import compressed_probe as cp  # noqa: E402


def random_instance(rng, ncols, nrows, density):
    pattern = [[] for _ in range(nrows)]
    for c in range(ncols):
        rows = rng.sample(range(nrows), rng.randint(1, min(3, nrows)))
        for r in rows:
            pattern[r].append(c)
    return [tuple(sorted(row)) for row in pattern]


def run_case(ncols, nrows, density, seed, switches=None):
    rng = random.Random(seed)
    pattern = random_instance(rng, ncols, nrows, density)
    plan = cp.plan_probes(ncols, pattern, switches)
    assert plan.calls >= plan.lower_bound

    full = {}
    bound = {(r, c) for r in range(nrows) for c in pattern[r]}
    for r, c in bound:
        full[(r, c)] = rng.randint(1, 9) if rng.random() < 0.7 else 0
    nonzero = {rc: v for rc, v in full.items() if v != 0}

    calls = []

    def derivative(x):
        calls.append(tuple(x))
        assert len(x) == ncols
        assert set(x) <= {0, 1}
        out = [0] * nrows
        for (r, c), v in nonzero.items():
            if x[c]:
                out[r] += v
        return out

    replies = cp.run_probes(plan, derivative)
    report = cp.decode_replies(plan, replies)
    assert len(calls) == plan.calls
    for (r, c), v in full.items():
        assert report.values[(r, c)] == v, ((r, c), report.values.get((r, c)), v)
    assert set(report.values) == set(full)
    return plan.calls


def main():
    worst = 0
    for seed in range(200):
        ncols = 14
        nrows = random.Random(seed).randint(2, 12)
        k = run_case(ncols, nrows, 0.3, seed)
        worst = max(worst, k)
        if seed % 50 == 0:
            print(f"seed {seed}: rounds={k}")
    print("worst rounds:", worst)

    for ncols in (14, 16, 18):
        t0 = time.perf_counter()
        pattern = [[c for c in range(ncols)] for _ in range(3)]
        plan = cp.plan_probes(ncols, pattern)
        t = time.perf_counter() - t0
        print(f"ncols={ncols} clique-ish: rounds={plan.calls} time={t:.2f}s")


if __name__ == "__main__":
    main()
