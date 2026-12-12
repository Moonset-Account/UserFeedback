#!/usr/local/bin/python3
"""Local verification entry point for the N09 routing task.

Runs the project implementation (solution.cpp) against the published
reference (N09.cpp) on this machine and reports observations:

  * functional equality: identical output size, full-output fingerprint and
    the printed leading values for every (variant, seed) tested;
  * boundary coverage: the 12x12 variant and the 120x120 full grid, including
    blocked cells, co-located stations and equal-cost ties, across many seeds;
  * runtime target: on the 120x120 full grid the implementation must finish in
    at most a quarter of the reference's single-threaded time on this host.

Exit code 0 iff every check passes, non-zero otherwise.
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build")
CXX = os.environ.get("CXX", "g++")
CXXFLAGS = ["-O2", "-std=c++17"]
REF_SRC = os.path.join(ROOT, "N09.cpp")
SOL_SRC = os.path.join(ROOT, "solution.cpp")


def fail(msg):
    print("FAIL: " + msg)
    sys.exit(1)


def build(src, out):
    os.makedirs(BUILD, exist_ok=True)
    cmd = [CXX] + CXXFLAGS + ["-o", out, src]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        fail("compilation failed for " + src)
    return out


def run(exe, args):
    proc = subprocess.run([exe] + [str(a) for a in args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        fail("%s %s exited %d: %s" % (exe, args, proc.returncode, proc.stderr.strip()))
    lines = proc.stdout.strip().splitlines()
    head = lines[0].split()
    size = int(head[0])
    fp = int(head[1])
    slow = float(head[2])
    fast = float(head[3]) if len(head) > 3 else None
    values = lines[1] if len(lines) > 1 else ""
    return size, fp, slow, fast, values


def main():
    print("== building ==")
    ref = build(REF_SRC, os.path.join(BUILD, "n09_ref"))
    sol = build(SOL_SRC, os.path.join(BUILD, "n09_sol"))
    print("  reference:", ref)
    print("  solution :", sol)

    # ---- functional equality across variants and seeds (repeats=1) ----
    seeds = list(range(1, 41)) + [42, 77, 99, 123, 500, 2026, 31337]
    print("\n== functional equality (size, fingerprint, leading values) ==")
    checked = 0
    for kind in (0, 1):
        for seed in seeds:
            r = run(ref, [kind, seed, 1, "values"])
            s = run(sol, [kind, seed, 1, "values"])
            if r[0] != s[0]:
                fail("size mismatch kind=%d seed=%d: %d vs %d" % (kind, seed, r[0], s[0]))
            if r[1] != s[1]:
                fail("fingerprint mismatch kind=%d seed=%d: %d vs %d"
                     % (kind, seed, r[1], s[1]))
            if r[4] != s[4]:
                fail("value mismatch kind=%d seed=%d:\n  ref=%s\n  sol=%s"
                     % (kind, seed, r[4], s[4]))
            checked += 1
    print("  %d configurations match exactly (both variants, %d seeds)"
          % (checked, len(seeds)))

    # ---- full-grid output shape / boundary signal ----
    print("\n== full-grid shape (120x120, 96 stations) ==")
    size, fp, _, _, values = run(sol, [1, 17, 1, "values"])
    expected_size = 120 * 120 * 4
    if size != expected_size:
        fail("full-grid output size %d != %d" % (size, expected_size))
    print("  output length = %d (120*120*4, id/cost x preferred/backup)" % size)
    print("  leading values:", values)

    # ---- runtime target: <= quarter of reference on the full grid ----
    print("\n== runtime (full 120x120 grid, single threaded, median of 7) ==")
    timing_seeds = [17, 42, 99, 2026]
    worst_ratio = 0.0
    for seed in timing_seeds:
        _, _, ref_ms, ref_fast, _ = run(ref, [1, seed, 7])
        _, _, sol_ms, sol_fast, _ = run(sol, [1, seed, 7])
        ratio = sol_ms / ref_ms
        worst_ratio = max(worst_ratio, ratio)
        print("  seed %-5d reference %8.3f ms   solution %7.3f ms   ratio %6.3f (target <= 0.250)"
              % (seed, ref_ms, sol_ms, ratio))
        if ref_fast is not None or sol_fast is not None:
            fail("unexpected second timing path reported (expected single-threaded)")
        if ratio > 0.25:
            fail("seed %d full-grid time ratio %.3f exceeds 0.25" % (seed, ratio))
    print("  worst ratio = %.3f  (speedup ~%.1fx)" % (worst_ratio, 1.0 / worst_ratio))

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
