#!/usr/local/bin/python3
"""Local verification entry point for the N23 slot-scheduling task.

Run with:
    /usr/local/bin/python3 verify.py

Steps:
  1. Build the published reference (N23.cpp), the optimized solution
     (solution.cpp) and the edge/fuzz cross-check (edge_tests.cpp).
  2. Functional check: reference vs solution must emit identical
     fingerprints and full output value lines for every benchmark
     variant / seed / print mode.
  3. Edge-case + randomized validation: solution logic is compared with
     a direct brute-force transcription of the reference algorithm.
  4. Performance check: for the full batch (3200 slots, 41000 jobs,
     variants 1 and 2), the solution's median time must be at most half
     of the reference's median time on this machine.

Exits non-zero (with a diagnostic) on any failure. All work stays inside
the project directory and uses only local processes.
"""

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CXX = "/usr/bin/clang++"
CXXFLAGS = ["-std=c++17", "-O2"]

# Half-of-baseline requirement from the task statement.
TIME_RATIO_LIMIT = 0.5
# Require a safety margin over noisy machines: observed ratio is ~0.1-0.2.
TIMING_TRIALS = 5
BENCH_REPEATS = 5
SEEDS = [1, 17, 42, 99, 123456]
VARIANTS = [0, 1, 2]
FULL_VARIANTS = [1, 2]


class Failure(Exception):
    pass


def run(cmd, **kwargs):
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, **kwargs)
    if proc.returncode != 0:
        raise Failure(
            "command failed (rc=%d): %s\nstdout:\n%s\nstderr:\n%s"
            % (proc.returncode, " ".join(cmd), proc.stdout, proc.stderr)
        )
    return proc


def build(target, source):
    path = os.path.join(ROOT, target)
    run([CXX] + CXXFLAGS + ["-o", path, os.path.join(ROOT, source)])
    return path


def bench_output(binary, variant, seed, repeats, mode):
    proc = run([binary, str(variant), str(seed), str(repeats), mode])
    lines = proc.stdout.splitlines()
    header = lines[0].split()
    size, fingerprint, median_ms = header[0], header[1], float(header[2])
    values = lines[1] if len(lines) > 1 else ""
    return size, fingerprint, median_ms, values


def main():
    observations = []

    def log(msg):
        observations.append(msg)
        print(msg, flush=True)

    if not os.path.exists(os.path.join(ROOT, "N23.cpp")):
        raise Failure("reference material N23.cpp is missing")

    # ---- 1. build -----------------------------------------------------------
    log("== building binaries ==")
    ref = build("ref_bench", "N23.cpp")
    sol = build("sol_bench", "solution.cpp")
    edge = build("edge_tests", "edge_tests.cpp")
    log("built ref_bench, sol_bench, edge_tests with %s %s" % (CXX, " ".join(CXXFLAGS)))

    # ---- 2. functional parity ----------------------------------------------
    log("== functional parity: fingerprints and full output streams ==")
    checked = 0
    for variant in VARIANTS:
        for seed in SEEDS:
            for mode in ("values", "all"):
                r_size, r_fp, _, r_vals = bench_output(ref, variant, seed, 3, mode)
                s_size, s_fp, _, s_vals = bench_output(sol, variant, seed, 3, mode)
                if (r_size, r_fp, r_vals) != (s_size, s_fp, s_vals):
                    raise Failure(
                        "output mismatch variant=%d seed=%d mode=%s\n"
                        "reference: size=%s fp=%s values=%s\n"
                        "solution : size=%s fp=%s values=%s"
                        % (variant, seed, mode, r_size, r_fp, r_vals[:80],
                           s_size, s_fp, s_vals[:80])
                    )
                checked += 1
    log("functional parity OK: %d reference-vs-solution runs identical" % checked)

    # ---- 3. edge / fuzz tests against brute force --------------------------
    log("== edge cases and randomized brute-force cross-checks ==")
    proc = subprocess.run([edge], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise Failure("edge/fuzz tests failed:\n" + proc.stdout + proc.stderr)
    passed = proc.stdout.count("ok:")
    log("edge/fuzz OK: %d scenarios passed (including full 3200x41000 brute force)" % passed)

    # ---- 4. timing ----------------------------------------------------------
    log("== performance: full-batch median time, solution must be <= 50% of reference ==")
    overall_ok = True
    for variant in FULL_VARIANTS:
        ref_medians, sol_medians = [], []
        for _ in range(TIMING_TRIALS):
            _, _, ref_ms, _ = bench_output(ref, variant, 17, BENCH_REPEATS, "values")
            _, _, sol_ms, _ = bench_output(sol, variant, 17, BENCH_REPEATS, "values")
            ref_medians.append(ref_ms)
            sol_medians.append(sol_ms)
        # Best-of-trials medians: least noisy representative on each side.
        ref_best, sol_best = min(ref_medians), min(sol_medians)
        ratio = sol_best / ref_best
        speedup = ref_best / sol_best
        ok = ratio <= TIME_RATIO_LIMIT
        overall_ok &= ok
        log(
            "variant=%d n=3200 q=41000  reference=%.3f ms  solution=%.3f ms  "
            "ratio=%.4f (limit %.2f)  speedup=%.2fx  %s"
            % (variant, ref_best, sol_best, ratio, TIME_RATIO_LIMIT, speedup,
               "PASS" if ok else "FAIL")
        )
        log("  reference trial medians: %s" % ["%.3f" % x for x in ref_medians])
        log("  solution  trial medians: %s" % ["%.3f" % x for x in sol_medians])

    if not overall_ok:
        raise Failure("performance requirement not met: solution slower than half the reference")

    log("")
    log("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as exc:
        print("VERIFICATION FAILED: %s" % exc, file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - report unexpected errors as failure too
        print("VERIFICATION ERROR: %r" % exc, file=sys.stderr)
        sys.exit(2)
