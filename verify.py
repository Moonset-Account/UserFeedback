"""Local verification entry point.

Run as:  /usr/local/bin/python3 verify.py

Builds the published fixtures from S11.py (kept as the public reference),
evaluates the reference implementation and the project implementation
(solution.mutual_information) on identical inputs, and checks:

  * relative error of the mutual-information reading <= 3e-11
  * peak temporary allocation of the implementation <= 2 MiB (tracemalloc)

Prints observed values as JSON.  Exits non-zero if any check fails.
"""

import json
import math
import sys
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

import S11
from solution import mutual_information

REL_TOL = 3e-11
MEM_LIMIT = 2 * 1024 * 1024  # 2 MiB


def run_case(tier, seed, repeats=3):
    rng = np.random.default_rng(seed)
    data, reference = S11.fixture(rng, tier)
    a, b, w = data["a"], data["b"], data["w"]

    expected = float(np.asarray(reference()).ravel()[0])

    # Peak temporary allocation of the implementation itself.
    tracemalloc.start()
    got = mutual_information(a, b, w)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # Deterministic re-runs (result must be stable).
    for _ in range(repeats - 1):
        again = mutual_information(a, b, w)
        assert again == got, "non-deterministic result"

    rel_err = abs(got - expected) / abs(expected) if expected != 0 else abs(got)
    return {
        "tier": tier,
        "seed": seed,
        "n_observations": int(len(a)),
        "n_classes": int(data["classes"]),
        "weight_span": f"{int(w.min())}..{int(w.max())}",
        "reference": expected,
        "observed": got,
        "relative_error": rel_err,
        "peak_temp_bytes": peak,
        "rel_err_ok": bool(rel_err <= REL_TOL),
        "memory_ok": bool(peak <= MEM_LIMIT),
    }


def main():
    cases = [
        (0, 17),  # small published default
        (1, 17),  # full tier: 8800 obs, 1450 classes, 1e9 weight span
        (1, 3),
        (1, 12345),
    ]
    reports = [run_case(tier, seed) for tier, seed in cases]

    # Edge cases: empty input, zero weights, single pair, relabeling invariance.
    edge = {}
    edge["empty"] = mutual_information([], [], [])
    edge["zero_weights"] = mutual_information([0, 1], [0, 1], [0, 0])
    edge["single_pair"] = mutual_information([5], [7], [4])
    rng = np.random.default_rng(99)
    a = rng.integers(0, 1450, 8800)
    b = rng.integers(0, 1450, 8800)
    w = rng.integers(1, 12, 8800)
    w[::9] *= 10**9
    base = mutual_information(a, b, w)
    perm = rng.permutation(1450)
    relabeled = mutual_information(perm[a], perm[b], w)
    edge["relabel_invariant"] = bool(base == relabeled)
    edge_ok = (
        edge["empty"] == 0.0
        and edge["zero_weights"] == 0.0
        and edge["single_pair"] == 0.0
        and edge["relabel_invariant"]
    )

    ok = all(r["rel_err_ok"] and r["memory_ok"] for r in reports) and edge_ok
    print(json.dumps({
        "ok": ok,
        "rel_tol": REL_TOL,
        "mem_limit_bytes": MEM_LIMIT,
        "cases": reports,
        "edge_cases": edge,
    }, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
