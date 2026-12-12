#!/usr/bin/env python3
"""Local verification entry for the ring-sensor batched readout.

Run with:  /usr/local/bin/python3 verify.py

Checks implemented (each prints observed values; failure => exit code 1):
  1. Correctness vs B05.py reference on tiers 0/1/2 and several seeds:
     absolute and relative element-wise error <= 1e-8 (actually bit-identical).
  2. All-missing query points read exactly 0.0; hand-checked seam and
     partially-missing quarter-pixel cases.
  3. Single-coordinate calls and mixed-batch calls give identical brightness.
  4. Single-thread timing: median batched time <= 1/4 of per-image reference.
  5. Maximum single CPU tensor allocation (output included) <= 384 KiB,
     measured with torch.profiler CPU memory events.
"""

import argparse
import json
import os
import sys
import time
from statistics import median

# Make the project root importable even under "python -I" (isolated mode),
# where the script directory is not placed on sys.path automatically.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch

import B05
from solution import ring_bilinear_batch, solve, _ALLOC_LIMIT_BYTES

SEEDS = (1, 17, 42, 2024, 123456)
TIERS = (0, 1, 2)
ABS_TOL = 1e-8
REL_TOL = 1e-8
TIME_RATIO_LIMIT = 0.25


def emit(record):
    print(json.dumps(record, ensure_ascii=False, allow_nan=False), flush=True)


def check_correctness():
    emit({"check": "correctness", "detail": "vs B05 reference, abs/rel tol 1e-8"})
    ok = True
    for tier in TIERS:
        for seed in SEEDS:
            data, reference = B05.fixture(seed, tier)
            want = reference()
            got = ring_bilinear_batch(data["img"], data["valid"], data["x"], data["y"])
            got_solve = solve(data)
            if not torch.equal(got, got_solve):
                emit({"check": "correctness", "status": "FAIL",
                      "reason": "solve() wrapper mismatch", "tier": tier, "seed": seed})
                ok = False
                continue
            abs_err = (got - want).abs().max().item()
            denom = torch.where(want != 0, want.abs(),
                                torch.ones_like(want))
            rel_err = ((got - want).abs() / denom).max().item()
            bitwise = torch.equal(got, want)
            n_missing = int((got[want == 0] == 0).sum())
            n_missing_total = int((want == 0).sum())
            passed = abs_err <= ABS_TOL and rel_err <= REL_TOL \
                and n_missing == n_missing_total
            emit({"tier": tier, "seed": seed, "shape": list(got.shape),
                  "max_abs_err": abs_err, "max_rel_err": rel_err,
                  "bitwise_identical": bitwise,
                  "all_missing_exactly_zero": n_missing == n_missing_total,
                  "n_zero_points": n_missing_total, "status": "PASS" if passed else "FAIL"})
            ok = ok and passed
    return ok


def check_hand_crafted():
    """Tiny ring with known values: seam wrap, partial miss, full miss."""
    emit({"check": "hand_crafted_edge_cases"})
    ok = True
    # 1 image, 2 rows, 4 columns; integer pixel brightnesses.
    img = torch.tensor([[[10, 20, 30, 40],
                         [50, 60, 70, 80]]], dtype=torch.float64)
    valid = torch.ones(1, 2, 4, dtype=torch.bool)

    # Query exactly on the seam between column 3 and wrapped column 0,
    # row 0, pixel centre (x = 4*4 = 16 -> base col 4 wraps to 0).
    x = torch.tensor([[16, 17]])      # centre of wrapped col0; 1/4 toward col1
    y = torch.tensor([[0, 0]])
    out = ring_bilinear_batch(img, valid, x, y)
    # Point 0: k=4 -> col 0 both corners (i=0 col 4%4=0, i=1 col 5%4=1),
    # weights: i0 wx=4, i1 wx=0 => value 10 exactly.
    # Point 1: rx=1 => weights 3/4 col0, 1/4 col1 => 0.75*10+0.25*20=12.5
    expect = [10.0, 12.5]
    for got, want in zip(out[0].tolist(), expect):
        passed = abs(got - want) <= 1e-12
        emit({"case": "seam_wrap", "got": got, "expected": want,
              "status": "PASS" if passed else "FAIL"})
        ok = ok and passed

    # Partially missing: invalidate column 0. Point 1 keeps only the col1
    # quarter weight -> renormalised readout is 20.0.
    v2 = valid.clone()
    v2[0, :, 0] = False
    out2 = ring_bilinear_batch(img, v2, x, y)
    got2 = out2[0, 1].item()
    passed = abs(got2 - 20.0) <= 1e-12
    emit({"case": "partial_missing_renormalise", "got": got2, "expected": 20.0,
          "status": "PASS" if passed else "FAIL"})
    ok = ok and passed

    # Fully missing readout is exactly 0.0.
    v3 = torch.zeros(1, 2, 4, dtype=torch.bool)
    out3 = ring_bilinear_batch(img, v3, x, y)
    all_zero = bool((out3 == 0.0).all())
    emit({"case": "all_missing_is_zero", "values": out3.tolist(),
          "status": "PASS" if all_zero else "FAIL"})
    ok = ok and all_zero

    # Out-of-range vertical coordinates (negative / beyond bottom) -> 0.
    xb = torch.zeros(1, 2, dtype=torch.long)
    yb = torch.tensor([[-4, 4 * 2 + 3]])
    outb = ring_bilinear_batch(img, valid, xb, yb)
    edge_zero = bool((outb == 0.0).all())
    emit({"case": "vertical_out_of_range_zero", "values": outb.tolist(),
          "status": "PASS" if edge_zero else "FAIL"})
    ok = ok and edge_zero
    return ok


def check_single_vs_batch():
    emit({"check": "single_vs_mixed_batch_brightness"})
    ok = True
    for tier in (1, 2):
        data, _ = B05.fixture(17, tier)
        img, v, x, y = data["img"], data["valid"], data["x"], data["y"]
        full = ring_bilinear_batch(img, v, x, y)
        mismatch = 0
        for i in range(img.shape[0]):
            single = ring_bilinear_batch(img[i:i + 1], v[i:i + 1],
                                         x[i:i + 1], y[i:i + 1])
            if not torch.equal(single[0], full[i]):
                mismatch += 1
        passed = mismatch == 0
        emit({"tier": tier, "images": img.shape[0], "mismatches": mismatch,
              "status": "PASS" if passed else "FAIL"})
        ok = ok and passed
    return ok


def _time(fn, repeats):
    fn()  # warmup
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - t0) / 1e6)
    return median(samples), samples


def check_timing(repeats):
    emit({"check": "timing", "detail": "single thread, median of repeats",
          "ratio_limit": TIME_RATIO_LIMIT})
    torch.set_num_threads(1)
    ok = True
    for tier in (1, 2):
        data, reference = B05.fixture(17, tier)
        ref_ms, ref_runs = _time(reference, repeats)
        batched_ms, bat_runs = _time(
            lambda: ring_bilinear_batch(data["img"], data["valid"],
                                        data["x"], data["y"]), repeats)
        ratio = batched_ms / ref_ms
        passed = ratio <= TIME_RATIO_LIMIT
        emit({"tier": tier, "threads": torch.get_num_threads(),
              "reference_ms": round(ref_ms, 4),
              "batched_ms": round(batched_ms, 4),
              "ratio": round(ratio, 4),
              "reference_runs_ms": [round(s, 3) for s in ref_runs],
              "batched_runs_ms": [round(s, 3) for s in bat_runs],
              "status": "PASS" if passed else "FAIL"})
        ok = ok and passed
    return ok


def check_allocation():
    emit({"check": "allocation", "limit_kib": _ALLOC_LIMIT_BYTES / 1024})
    ok = True
    for tier in (1, 2):
        data, _ = B05.fixture(17, tier)
        # Warmup so caches/allocator state is steady.
        ring_bilinear_batch(data["img"], data["valid"], data["x"], data["y"])
        with torch.profiler.profile(
                activities=[torch.profiler.ProfilerActivity.CPU],
                profile_memory=True) as prof:
            out = ring_bilinear_batch(data["img"], data["valid"],
                                      data["x"], data["y"])
        sizes = [e.cpu_memory_usage for e in prof.events()
                 if e.cpu_memory_usage > 0]
        max_bytes = max(sizes)
        output_bytes = out.element_size() * out.nelement()
        passed = max_bytes <= _ALLOC_LIMIT_BYTES and output_bytes <= _ALLOC_LIMIT_BYTES
        emit({"tier": tier, "max_single_alloc_bytes": max_bytes,
              "max_single_alloc_kib": round(max_bytes / 1024, 4),
              "output_bytes": output_bytes,
              "output_kib": round(output_bytes / 1024, 4),
              "num_alloc_events": len(sizes),
              "status": "PASS" if passed else "FAIL"})
        ok = ok and passed
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=9,
                        help="timing repetitions (median reported)")
    args = parser.parse_args()

    if torch.get_num_threads() != 1:
        torch.set_num_threads(1)

    results = {
        "correctness": check_correctness(),
        "hand_crafted": check_hand_crafted(),
        "single_vs_batch": check_single_vs_batch(),
        "timing": check_timing(args.repeats),
        "allocation": check_allocation(),
    }
    emit({"summary": results,
          "all_pass": all(results.values()),
          "tolerances": {"abs": ABS_TOL, "rel": REL_TOL,
                         "time_ratio": TIME_RATIO_LIMIT,
                         "alloc_kib": _ALLOC_LIMIT_BYTES / 1024}})
    if not all(results.values()):
        sys.exit(1)
    emit({"status": "ALL CHECKS PASSED"})


if __name__ == "__main__":
    main()
