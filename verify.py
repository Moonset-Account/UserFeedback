#!/usr/local/bin/python3
"""Local verification entry point for the snapshot-history task.

Run with:  /usr/local/bin/python3 verify.py

What this script does
---------------------
1. Compiles the project implementation (solution.cpp) with the same flags used
   for the published reference (N05.cpp), so timings are directly comparable.
2. Compiles the shipped reference N05.cpp as an independent oracle.
3. Checks *exact* answer equality between the implementation and BOTH
   - the shipped reference binary, and
   - an independent pure-Python oracle that re-implements the stated semantics
     directly from the dumped workload (so the check does not merely trust the
     C++ reference).
   This covers the large workload, small workloads, several seeds, and the
   hand-written edge cases in `solution.cpp --check`.
4. Measures the median wall time of the implementation on the benchmark
   workload (variants 1 and 2) and on the reference binary, and asserts the
   implementation is below 20% of the same-machine reference baseline.

Exit code is non-zero if any check fails.  All observed values are printed.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
REF_SRC = os.path.join(ROOT, "N05.cpp")
SOL_SRC = os.path.join(ROOT, "solution.cpp")
CXX = os.environ.get("CXX", "clang++")
CXXFLAGS = ["-O2", "-std=c++17"]

# Benchmark-size variants in N05.cpp: kind 1 and kind 2 both use n=28000.
BENCH_VARIANTS = [1, 2]
BENCH_SEEDS = [17, 1, 20261212]
SMALL_VARIANTS = [0]
SMALL_SEEDS = [17, 1, 42]

TIME_LIMIT_FRACTION = 0.20

failures = []
observations = []


def record(name, ok, detail):
    observations.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    if not ok:
        failures.append(name)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def compile_binary(src, out, extra=None):
    cmd = [CXX] + CXXFLAGS + (extra or []) + ["-o", out, src]
    r = run(cmd)
    if r.returncode != 0:
        raise RuntimeError(f"compile failed: {' '.join(cmd)}\n{r.stderr}")
    return out


def parse_bench(stdout):
    """bench output: '<count> <fingerprint> <ms> [values...]'"""
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    head = lines[0].split()
    count = int(head[0])
    fingerprint = int(head[1])
    ms = float(head[2])
    values = None
    if len(lines) > 1:
        values = [int(x) for x in lines[1].split()]
    return count, fingerprint, ms, values


def python_oracle(cells, changes, queries):
    """Independent reference for the stated semantics.

    Writes are visited in log order; for each cell we keep the best
    (logical_time, log_index) seen so far, then answer queries by scanning the
    per-cell history for the latest write with time <= t.  This is deliberately
    written differently from the C++ solution (dict-of-lists + linear/scan
    logic) so a shared bug is unlikely.
    """
    history = {}
    for idx, (cell, t, v) in enumerate(changes):
        history.setdefault(cell, []).append((t, idx, v))
    # Sort by (time, log index) ascending; last element <= t is the answer.
    for cell in history:
        history[cell].sort()
    out = []
    for cell, t in queries:
        ans = 0
        for (wt, _idx, wv) in history.get(cell, ()):
            if wt <= t:
                ans = wv
            else:
                break
        out.append(ans)
    return out


def dump_workload(bin_sol, kind, seed):
    r = run([bin_sol, "--dump", str(kind), str(seed)])
    if r.returncode != 0:
        raise RuntimeError(f"--dump failed for kind={kind} seed={seed}: {r.stderr}")
    lines = r.stdout.splitlines()
    cells, n, q = (int(x) for x in lines[0].split())
    changes = []
    for i in range(n):
        c, t, v = (int(x) for x in lines[1 + i].split())
        changes.append((c, t, v))
    queries = []
    for i in range(q):
        c, t = (int(x) for x in lines[1 + n + i].split())
        queries.append((c, t))
    return cells, changes, queries


def check_exact_equality(bin_ref, bin_sol, kind, seed, use_python):
    """Compare implementation vs reference binary (and vs Python oracle)."""
    tag = f"exact match kind={kind} seed={seed}"

    ref = run([bin_ref, str(kind), str(seed), "1", "all"])
    sol = run([bin_sol, str(kind), str(seed), "1", "all"])
    if ref.returncode != 0 or sol.returncode != 0:
        record(tag, False, f"nonzero exit ref={ref.returncode} sol={sol.returncode}")
        return
    r_count, r_fp, _, r_vals = parse_bench(ref.stdout)
    s_count, s_fp, _, s_vals = parse_bench(sol.stdout)

    if r_count != s_count:
        record(tag, False, f"count differs ref={r_count} sol={s_count}")
        return
    if r_fp != s_fp:
        record(tag, False, f"fingerprint differs ref={r_fp} sol={s_fp}")
        return
    if r_vals != s_vals:
        first = next((i for i in range(min(len(r_vals), len(s_vals)))
                      if r_vals[i] != s_vals[i]), None)
        record(tag, False,
               f"value list differs at index {first}: "
               f"ref={r_vals[first] if first is not None else 'len'} "
               f"sol={s_vals[first] if first is not None else 'len'}")
        return

    detail = f"count={s_count} fingerprint={s_fp}"

    if use_python:
        cells, changes, queries = dump_workload(bin_sol, kind, seed)
        expected = python_oracle(cells, changes, queries)
        if expected == s_vals:
            detail += f" python_oracle=OK(n={len(expected)})"
        else:
            first = next((i for i in range(min(len(expected), len(s_vals)))
                          if expected[i] != s_vals[i]), None)
            record(tag + " [python oracle]", False,
                   f"differs at index {first}: "
                   f"py={expected[first] if first is not None else 'len'} "
                   f"sol={s_vals[first] if first is not None else 'len'}")
            return
    record(tag, True, detail)


def check_semantics_via_stdin(bin_sol):
    """Feed the dumped workload through --solve and compare to Python oracle."""
    cells, changes, queries = dump_workload(bin_sol, 2, 17)
    payload = [f"{cells} {len(changes)} {len(queries)}"]
    payload += [f"{c} {t} {v}" for (c, t, v) in changes]
    payload += [f"{c} {t}" for (c, t) in queries]
    stdin_data = "\n".join(payload) + "\n"
    r = run([bin_sol, "--solve"], input=stdin_data)
    ok = r.returncode == 0
    got = [int(x) for x in r.stdout.split()] if ok else []
    want = python_oracle(cells, changes, queries)
    record("stdin solve vs python oracle",
           ok and got == want,
           f"returncode={r.returncode} n={len(got)} match={got == want}")


def check_solution_self_check(bin_sol):
    r = run([bin_sol, "--check"])
    ok = r.returncode == 0 and "OK" in r.stdout
    record("solution.cpp --check (targeted + randomized vs built-in oracle)",
           ok, (r.stdout.strip() or r.stderr.strip() or "no output"))


def best_of(cmd, repeats=5):
    """Return median of `repeats` runs of a bench command (ms reported by binary)."""
    times = []
    for _ in range(repeats):
        r = run(cmd)
        if r.returncode != 0:
            raise RuntimeError(f"run failed: {cmd}: {r.stderr}")
        _, _, ms, _ = parse_bench(r.stdout)
        times.append(ms)
    times.sort()
    return times[len(times) // 2]


def check_speed(bin_ref, bin_sol):
    for kind in BENCH_VARIANTS:
        for seed in BENCH_SEEDS:
            ref_ms = best_of([bin_ref, str(kind), str(seed), "5"])
            sol_ms = best_of([bin_sol, str(kind), str(seed), "5"])
            ratio = sol_ms / ref_ms if ref_ms > 0 else float("inf")
            tag = f"speed kind={kind} seed={seed}"
            record(tag, ratio < TIME_LIMIT_FRACTION,
                   f"sol={sol_ms:.3f}ms ref={ref_ms:.3f}ms "
                   f"ratio={ratio*100:.2f}% (< {TIME_LIMIT_FRACTION*100:.0f}%)")


def main():
    if not os.path.exists(REF_SRC):
        print(f"FATAL: reference source missing: {REF_SRC}")
        return 2
    if not os.path.exists(SOL_SRC):
        print(f"FATAL: solution source missing: {SOL_SRC}")
        return 2

    tmp = tempfile.mkdtemp(prefix="n05-verify-")
    try:
        bin_ref = compile_binary(REF_SRC, os.path.join(tmp, "ref"))
        bin_sol = compile_binary(SOL_SRC, os.path.join(tmp, "sol"))
        print(f"compiler: {CXX} {' '.join(CXXFLAGS)}")
        print(f"reference: {REF_SRC}")
        print(f"solution : {SOL_SRC}")

        check_solution_self_check(bin_sol)
        check_semantics_via_stdin(bin_sol)

        for kind in BENCH_VARIANTS:
            for seed in BENCH_SEEDS:
                check_exact_equality(bin_ref, bin_sol, kind, seed, use_python=(seed == 17))
        for kind in SMALL_VARIANTS:
            for seed in SMALL_SEEDS:
                check_exact_equality(bin_ref, bin_sol, kind, seed, use_python=(seed == 17))

        check_speed(bin_ref, bin_sol)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(observations) - len(failures)}/{len(observations)} checks passed")
    if failures:
        print("FAILED checks: " + ", ".join(failures))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
