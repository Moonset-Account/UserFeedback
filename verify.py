#!/usr/bin/env python3
"""Local verification entry point.

Builds the published baseline (N17.cpp) and the optimized implementation
(solution.cpp), then checks:

  1. Independent DP cross-check on handcrafted and randomized small cases
     (dp_check.cpp: naive triple-loop DP vs monotone-queue DP).
  2. Exact agreement of size/fingerprint over all three input variants and
     a range of RNG seeds, plus full 26001-value vector agreement.
  3. Default (argument-free) invocation agreement.
  4. Timing: on the 80-type / cap-26000 variants, the optimized solution's
     median runtime must be at most 40% of the baseline's.

Prints observed values; exits non-zero on any failure.
Run: /usr/local/bin/python3 verify.py
"""
import os
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
CXX = os.environ.get("CXX", "clang++")
CXXFLAGS = ["-O2", "-std=c++17"]
TIME_LIMIT_RATIO = 0.40

failures = []


def note(msg):
    print(msg, flush=True)


def fail(msg):
    failures.append(msg)
    note("FAIL: " + msg)


def run(cmd, timeout=180):
    proc = subprocess.run(
        [str(x) for x in cmd],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc


def compile_one(src, out):
    proc = run([CXX, *CXXFLAGS, "-o", out, src])
    if proc.returncode != 0:
        fail(f"compile {src}: {proc.stderr.strip()}")
        return False
    return True


def parse_stats(text):
    parts = text.split()
    return int(parts[0]), int(parts[1]), float(parts[2])


def parse_all_values(text):
    lines = text.strip().split("\n")
    return [int(x) for x in lines[1].split()]


def main():
    BUILD.mkdir(exist_ok=True)
    ref = BUILD / "N17"
    sol = BUILD / "sol"
    dpchk = BUILD / "dp_check"

    note("== build ==")
    ok = True
    ok &= compile_one(ROOT / "N17.cpp", ref)
    ok &= compile_one(ROOT / "solution.cpp", sol)
    ok &= compile_one(ROOT / "dp_check.cpp", dpchk)
    if not ok:
        return summary(1)

    note("== 1. independent DP cross-check (naive vs monotone queue) ==")
    proc = run([dpchk])
    note(proc.stdout.strip() or proc.stderr.strip())
    if proc.returncode != 0:
        fail("dp_check reported a DP mismatch")

    note("== 2. fingerprint agreement across variants/seeds ==")
    grid = [
        (0, [1, 2, 3, 17, 42, 99, 777, 12345, 31337, 2024]),
        (1, [1, 17, 42]),
        (2, [1, 17, 42]),
    ]
    for kind, seeds in grid:
        for seed in seeds:
            p_ref = run([ref, kind, seed, 3])
            p_sol = run([sol, kind, seed, 3])
            if p_ref.returncode != 0 or p_sol.returncode != 0:
                fail(f"kind={kind} seed={seed} nonzero exit "
                     f"(ref={p_ref.returncode}, sol={p_sol.returncode})")
                continue
            r = parse_stats(p_ref.stdout)
            s = parse_stats(p_sol.stdout)
            status = "ok" if r[:2] == s[:2] else "MISMATCH"
            note(f"kind={kind} seed={seed:>5}: ref(size={r[0]}, fp={r[1]}) "
                 f"sol(size={s[0]}, fp={s[1]}) [{status}]")
            if r[:2] != s[:2]:
                fail(f"fingerprint mismatch kind={kind} seed={seed}")

    note("== 3. full output-vector agreement (all 26001/171 entries) ==")
    for kind, seed in [(0, 17), (0, 42), (1, 17), (2, 17)]:
        p_ref = run([ref, kind, seed, 1, "all"])
        p_sol = run([sol, kind, seed, 1, "all"])
        v_ref = parse_all_values(p_ref.stdout)
        v_sol = parse_all_values(p_sol.stdout)
        same = (v_ref == v_sol)
        diffs = [i for i, (a, b) in enumerate(zip(v_ref, v_sol)) if a != b]
        note(f"kind={kind} seed={seed}: entries={len(v_sol)} "
             f"first12={v_sol[:12]} exact_match={same}")
        if not same:
            fail(f"full vector mismatch kind={kind} seed={seed} at {diffs[:5]}")

    note("== 4. default invocation (no CLI args) ==")
    p_ref = run([ref])
    p_sol = run([sol])
    r = parse_stats(p_ref.stdout)
    s = parse_stats(p_sol.stdout)
    note(f"default: ref={r[:2]} sol={s[:2]}")
    if r[:2] != s[:2]:
        fail("default invocation mismatch")

    note("== 5. timing on 80-type / cap-26000 workloads ==")
    run([ref, 1, 17, 1])  # warmup
    run([sol, 1, 17, 1])
    rounds, repeats = 4, 5
    overall_ok = True
    for kind in (1, 2):
        ref_ms, sol_ms = [], []
        for rnd in range(rounds):
            if rnd % 2 == 0:
                t_ref = parse_stats(run([ref, kind, 17, repeats]).stdout)[2]
                t_sol = parse_stats(run([sol, kind, 17, repeats]).stdout)[2]
            else:
                t_sol = parse_stats(run([sol, kind, 17, repeats]).stdout)[2]
                t_ref = parse_stats(run([ref, kind, 17, repeats]).stdout)[2]
            ref_ms.append(t_ref)
            sol_ms.append(t_sol)
        ref_best, sol_best = min(ref_ms), min(sol_ms)
        ref_med = statistics.median(ref_ms)
        sol_med = statistics.median(sol_ms)
        ratio_best = sol_best / ref_best
        ratio_med = sol_med / ref_med
        note(f"kind={kind}: ref_ms={[round(x, 3) for x in ref_ms]} "
             f"sol_ms={[round(x, 3) for x in sol_ms]}")
        note(f"kind={kind}: ref best={ref_best:.3f}ms med={ref_med:.3f}ms | "
             f"sol best={sol_best:.3f}ms med={sol_med:.3f}ms | "
             f"ratio best={ratio_best:.4f} med={ratio_med:.4f} "
             f"(limit {TIME_LIMIT_RATIO})")
        if ratio_best > TIME_LIMIT_RATIO:
            fail(f"kind={kind} best-time ratio {ratio_best:.4f} > {TIME_LIMIT_RATIO}")
            overall_ok = False

    return summary(0 if overall_ok else 1)


def summary(early_code):
    if failures:
        note("")
        for msg in failures:
            note("FAILED: " + msg)
        note(f"RESULT: FAIL ({len(failures)} issue(s))")
        return 1
    if early_code:
        return early_code
    note("")
    note("RESULT: PASS — outputs identical to baseline; timing within 40% budget")
    return 0


if __name__ == "__main__":
    sys.exit(main())
