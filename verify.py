#!/usr/bin/env /usr/local/bin/python3
"""Local verification entry point for the classifier-replay task.

Run from anywhere:

    /usr/local/bin/python3 verify.py

What it does
------------
1. Compiles the untouched shipped reference (N15.cpp), the solution
   (solution.cpp) and the edge-case harness (test_index.cpp).
2. Runs the edge-case / differential harness (degenerate label sets, unseen
   labels, threshold 0, ties, extreme skew).
3. Compares full answer sequences of the solution against the reference for
   every workload variant and several seeds (count, fingerprint, values).
4. Measures counting+query time on the production-sized workloads and asserts
   the solution stays within one quarter of the reference baseline on the same
   machine.

Exit code is 0 only when every check passes; failures print the observed
values and return non-zero.
"""

import os
import shutil
import statistics
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build")

CXX = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++") or "c++"
FLAGS = ["-O2", "-std=c++17", "-I", ROOT]

# Workload variants from the shipped bench:
#   0 = tiny smoke fixture (130 IDs / 21 thresholds / 9 labels)
#   1 = production replay (270000 IDs / 52000 thresholds / 700 labels)
#   2 = production replay, more heavily skewed (same sizes)
PRODUCTION_VARIANTS = (1, 2)
ALL_VARIANTS = (0, 1, 2)
CORRECTNESS_SEEDS = (17, 1, 2, 3, 5, 7, 11)
PERF_SEEDS = (17, 3, 11, 29)
PERF_REPEATS = 15
PERF_TRIALS = 5
REQUIRED_RATIO = 0.25

failures = []


def fail(msg):
    failures.append(msg)
    print("FAIL: " + msg)


def compile_all():
    os.makedirs(BUILD, exist_ok=True)
    targets = {
        "n15_ref": ["N15.cpp"],
        "solution": ["solution.cpp"],
        "test_index": ["test_index.cpp"],
    }
    for name, sources in targets.items():
        out = os.path.join(BUILD, name)
        cmd = [CXX, *FLAGS, *sources, "-o", out]
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if proc.returncode != 0:
            fail("compilation of %s failed:\n%s" % (name, proc.stderr.strip()))
            return None
    return {name: os.path.join(BUILD, name) for name in targets}


def run(binary, variant, seed, repeats=3, mode=None):
    cmd = [binary, str(variant), str(seed), str(repeats)]
    if mode:
        cmd.append(mode)
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        return proc.returncode, None
    lines = proc.stdout.splitlines()
    header = lines[0].split()
    values = lines[1].split() if len(lines) > 1 else []
    return proc.returncode, {
        "count": int(header[0]),
        "fingerprint": int(header[1]),
        "median_ms": float(header[2]),
        "values": values,
    }


def check_edge_cases(binaries):
    proc = subprocess.run([binaries["test_index"]], cwd=ROOT, capture_output=True, text=True)
    print("edge-case/differential harness:")
    for line in proc.stdout.splitlines():
        print("  " + line)
    if proc.returncode != 0 or "ALL_CHECKS_PASS" not in proc.stdout:
        fail("edge-case/differential harness did not pass (exit %d)" % proc.returncode)


def check_correctness(binaries):
    print("\ncorrectness (solution vs reference, full answer sequences):")
    mismatches = 0
    for variant in ALL_VARIANTS:
        for seed in CORRECTNESS_SEEDS:
            rc_ref, ref = run(binaries["n15_ref"], variant, seed, 2, "all")
            rc_sol, sol = run(binaries["solution"], variant, seed, 2, "all")
            if rc_ref != 0 or rc_sol != 0 or ref is None or sol is None:
                fail("variant %d seed %d: non-zero exit (ref=%d sol=%d)" % (variant, seed, rc_ref, rc_sol))
                mismatches += 1
                continue
            same = (
                ref["count"] == sol["count"]
                and ref["fingerprint"] == sol["fingerprint"]
                and ref["values"] == sol["values"]
            )
            status = "ok" if same else "MISMATCH"
            print(
                "  variant %d seed %2d: count=%d fingerprint=%d %s"
                % (variant, seed, sol["count"], sol["fingerprint"], status)
            )
            if not same:
                fail(
                    "variant %d seed %d answers differ (ref count=%d fp=%d, sol count=%d fp=%d)"
                    % (variant, seed, ref["count"], ref["fingerprint"], sol["count"], sol["fingerprint"])
                )
                mismatches += 1
    print("  %d comparison(s) mismatched" % mismatches)


def median_ms(binary, variant, seed):
    samples = []
    for _ in range(PERF_TRIALS):
        _, res = run(binary, variant, seed, PERF_REPEATS)
        if res is None:
            fail("timing run failed for %s variant %d seed %d" % (os.path.basename(binary), variant, seed))
            return None
        samples.append(res["median_ms"])
    return statistics.median(samples)


def check_performance(binaries):
    print("\nperformance (counting+query, production workloads, same machine):")
    print("  requirement: solution <= %.2f x reference; repeats=%d, trials=%d"
          % (REQUIRED_RATIO, PERF_REPEATS, PERF_TRIALS))
    for variant in PRODUCTION_VARIANTS:
        for seed in PERF_SEEDS:
            ref_ms = median_ms(binaries["n15_ref"], variant, seed)
            sol_ms = median_ms(binaries["solution"], variant, seed)
            if ref_ms is None or sol_ms is None:
                continue
            ratio = sol_ms / ref_ms if ref_ms > 0 else float("inf")
            ok = ratio <= REQUIRED_RATIO
            print(
                "  variant %d seed %2d: reference=%7.3f ms  solution=%7.3f ms  ratio=%5.3f  %s"
                % (variant, seed, ref_ms, sol_ms, ratio, "ok" if ok else "TOO SLOW")
            )
            if not ok:
                fail(
                    "variant %d seed %d too slow: %.3f ms vs reference %.3f ms (ratio %.3f > %.2f)"
                    % (variant, seed, sol_ms, ref_ms, ratio, REQUIRED_RATIO)
                )


def main():
    print("compiler: %s" % CXX)
    binaries = compile_all()
    if binaries is None:
        print("\nVERIFICATION FAILED")
        return 1
    check_edge_cases(binaries)
    check_correctness(binaries)
    check_performance(binaries)
    if failures:
        print("\nVERIFICATION FAILED (%d issue(s))" % len(failures))
        return 1
    print("\nVERIFICATION PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
