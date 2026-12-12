"""Local verification entry point.

Usage:
    /usr/local/bin/python3 verify.py

Checks:
  1. Exact element-wise agreement with B29.reference on full 96-task fixtures
     across several seeds (missing samples, singleton class, zeroed rows).
  2. Synthetic edge cases: no candidate class, exact score ties, dead rows.
  3. Permuted task order / split batches give identical results when regrouped
     by task id.
  4. Timing: full-batch CPU single-thread runtime of solution.predict is at
     most 1/20 of the per-sample-style B29.reference baseline.

Exits non-zero on any failure.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch

torch.set_num_threads(1)

from B29 import fixture, reference
from solution import predict

SEEDS = (17, 23, 41)
TIMING_SEED = 17
TIME_LIMIT_FRACTION = 1.0 / 20.0
failures = []


def check(cond, msg):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {msg}")
    if not cond:
        failures.append(msg)
    return cond


def exact_against_reference(seed):
    x, labels, live = fixture(seed)
    ref = reference(x, labels, live)
    got = predict(x, labels, live)
    ok = torch.equal(got, ref) and got.dtype == torch.long
    check(ok, f"seed {seed}: exact match vs B29.reference over {x.shape[0]}x{x.shape[1]} cells")
    if not ok:
        mismatch = (got != ref).sum().item()
        print(f"    mismatching cells: {mismatch} / {ref.numel()}")
        idx = (got != ref).nonzero()[:5].tolist()
        print(f"    first mismatch indices (got, ref): {[(i, got[tuple(i)].item(), ref[tuple(i)].item()) for i in idx]}")
    if seed == 17:
        head = got.flatten()[:20].tolist()
        expected = [6, 5, 5, 5, -1, -1, 7, -1, 2, 3, 4, 1, 1, 1, 3, 0, 6, 0, 6, 6]
        check(head == expected, f"seed 17: first 20 predictions match published reference output {head}")
    # Dead cells must always be -1.
    check(torch.equal(got[~live], torch.full(((~live).sum().item(),), -1, dtype=torch.long)),
          f"seed {seed}: every missing sample maps to -1")
    return ok


def edge_cases():
    # (a) No candidate: every live sample is a singleton of its own class.
    x = torch.randint(-4, 5, (2, 5, 3), dtype=torch.long)
    labels = torch.zeros(2, 5, dtype=torch.long)
    labels[:, 1:] = torch.arange(1, 5)
    live = torch.zeros(2, 5, dtype=torch.bool)
    live[:, 0] = True
    got = predict(x, labels, live)
    check(torch.equal(got, torch.full_like(got, -1)),
          "edge: singleton-only task with no LOO candidate returns -1")
    ref = reference(x, labels, live)
    check(torch.equal(got, ref), "edge: no-candidate case matches reference")

    # (b) Exact score ties: all-zero embeddings -> every candidate fraction 0,
    #     smallest class id must win.
    x = torch.zeros(1, 6, 3, dtype=torch.long)
    labels = torch.tensor([[0, 0, 1, 1, 2, 2]])
    live = torch.ones(1, 6, dtype=torch.bool)
    got = predict(x, labels, live)
    check((got == 0).all().item(), f"edge: tied fractions resolve to smallest class id, got {got.tolist()}")
    ref = reference(x, labels, live)
    check(torch.equal(got, ref), "edge: tie case matches reference")

    # (c) Dead rows mixed in: dead cells are -1 regardless of neighbors;
    #     live singleton samples fall back to the other class's prototype.
    x = torch.zeros(1, 4, 2, dtype=torch.long)
    labels = torch.tensor([[0, 1, 2, 3]])
    live = torch.tensor([[True, False, True, False]])
    got = predict(x, labels, live)
    # sample 0: own class empty after LOO, class 2 has one zero prototype -> 2
    # sample 2: symmetric -> 0; dead samples 1,3 -> -1
    check(got.tolist() == [[2, -1, 0, -1]], f"edge: dead/singleton mix -> {got.tolist()}")
    ref = reference(x, labels, live)
    check(torch.equal(got, ref), "edge: dead/singleton mix matches reference")

    # (d) Small random fixture cross-check.
    g = torch.Generator().manual_seed(123)
    x = torch.randint(-8, 9, (3, 12, 4), generator=g, dtype=torch.long)
    labels = torch.randint(0, 4, (3, 12), generator=g)
    live = torch.rand((3, 12), generator=g) > 0.3
    got = predict(x, labels, live)
    ref = reference(x, labels, live)
    check(torch.equal(got, ref), "edge: small random fixture matches reference")


def regroup_invariance(seed):
    x, labels, live = fixture(seed)
    full = predict(x, labels, live)

    # Shuffle task order, then regroup by task id (inverse permutation).
    g = torch.Generator().manual_seed(999)
    perm = torch.randperm(x.shape[0], generator=g)
    shuffled = predict(x[perm], labels[perm], live[perm])
    restored = torch.empty_like(shuffled)
    restored[perm] = shuffled
    check(torch.equal(restored, full), "regroup: shuffled task order restored by task id is identical")

    # Split into two batches and concatenate.
    half = x.shape[0] // 2
    batch_a = predict(x[:half], labels[:half], live[:half])
    batch_b = predict(x[half:], labels[half:], live[half:])
    check(torch.equal(torch.cat([batch_a, batch_b], dim=0), full),
          "regroup: split-batch results concatenated back are identical")


def timing_check(seed):
    x, labels, live = fixture(seed)
    # Warmup (allocator / kernel setup excluded from measured runs).
    _ = predict(x, labels, live)

    t0 = time.perf_counter()
    ref = reference(x, labels, live)
    t_ref = time.perf_counter() - t0

    best = float("inf")
    for _ in range(3):
        t0 = time.perf_counter()
        got = predict(x, labels, live)
        best = min(best, time.perf_counter() - t0)

    assert torch.equal(got, ref)
    budget = t_ref * TIME_LIMIT_FRACTION
    ratio = best / t_ref
    print(f"[time] reference full batch: {t_ref:.4f}s | solution best-of-3: {best:.4f}s "
          f"| ratio: {ratio:.4f} (limit {TIME_LIMIT_FRACTION:.4f}, budget {budget:.4f}s)")
    check(best <= budget, "timing: solution runtime <= 1/20 of reference baseline")


def main():
    print("== exact agreement on full 96-task fixtures ==")
    for seed in SEEDS:
        exact_against_reference(seed)

    print("\n== synthetic edge cases ==")
    edge_cases()

    print("\n== task regrouping / batching invariance ==")
    regroup_invariance(17)

    print("\n== CPU single-thread timing ==")
    timing_check(TIMING_SEED)

    print()
    if failures:
        print(f"VERIFICATION FAILED: {len(failures)} check(s) failed")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("VERIFICATION PASSED: all checks succeeded")


if __name__ == "__main__":
    main()
