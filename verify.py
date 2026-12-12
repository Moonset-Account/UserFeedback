#!/usr/bin/env python3
"""Local verification entry point for the N21 stable-sort task.

Run with:  /usr/local/bin/python3 verify.py

It compiles the public reference (N21.cpp) and the project implementation
(N21_impl.cpp), then checks three things against real process output:

  1. Correctness / equivalence -- for every variant and several seeds, the
     implementation's full sorted output must equal the reference's, value for
     value (count, fingerprint and every encoded score/id pair).
  2. Edge cases -- a dedicated harness compares the sort core against a stable
     sort oracle on empty, single, all-equal, negative-crowd, endpoint and
     threshold-straddling inputs, and re-checks ascending order, the score<->id
     pairing and tie stability.
  3. Performance -- on the bulk variants, single-threaded median sort+assembly
     time must be at most 55% of the reference on the same machine.

Prints the observed values and exits non-zero if any check fails.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CXX = shutil.which("clang++") or shutil.which("g++") or "clang++"
CXXFLAGS = ["-O2", "-std=c++17"]
PERF_RATIO = 0.55
REPEATS = 15
# Variants that carry the full 450k record set; variant 0 is the 150-row case.
BULK_VARIANTS = [1, 2]
ALL_VARIANTS = [0, 1, 2]
SEEDS = [17, 1, 2, 3, 12345, 999983]


def build(src, out, extra_include=None):
    cmd = [CXX] + CXXFLAGS + [src, "-o", out]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=HERE)
    if proc.returncode != 0:
        sys.stderr.write("compile failed for %s\n%s\n" % (src, proc.stderr))
        sys.exit(2)


def run(binary, args):
    proc = subprocess.run([binary] + [str(a) for a in args],
                          capture_output=True, text=True, cwd=HERE)
    if proc.returncode != 0:
        sys.stderr.write("run failed: %s %s (rc=%d)\n%s\n"
                         % (binary, args, proc.returncode, proc.stderr))
        sys.exit(2)
    return proc.stdout


def parse(out):
    """Return (count, fingerprint, median_ms, values_line_or_None)."""
    lines = out.splitlines()
    head = lines[0].split()
    count = int(head[0])
    fp = int(head[1])
    ms = float(head[2])
    values = lines[1].strip() if len(lines) > 1 else None
    return count, fp, ms, values


def main():
    tmpdir = tempfile.mkdtemp(prefix="n21-verify-")
    failures = []
    try:
        ref_bin = os.path.join(tmpdir, "ref")
        impl_bin = os.path.join(tmpdir, "impl")
        corr_bin = os.path.join(tmpdir, "correctness")
        build(os.path.join(HERE, "N21.cpp"), ref_bin)
        build(os.path.join(HERE, "N21_impl.cpp"), impl_bin)
        build(os.path.join(HERE, "tests", "correctness.cpp"), corr_bin)

        # ---- 1. equivalence with the reference, full value output ----------
        print("== equivalence with the public reference ==")
        for kind in ALL_VARIANTS:
            for seed in SEEDS:
                ref = run(ref_bin, [kind, seed, 3, "all"])
                got = run(impl_bin, [kind, seed, 3, "all"])
                rc, rf, _, rv = parse(ref)
                gc, gf, _, gv = parse(got)
                ok = (rc == gc) and (rf == gf) and (rv == gv)
                print("  variant=%d seed=%-6d count=%d fingerprint=%d values_match=%s"
                      % (kind, seed, gc, gf, rv == gv))
                if not ok:
                    failures.append("equivalence variant=%d seed=%d" % (kind, seed))

        # ---- 2. edge-case correctness harness ------------------------------
        print("== edge cases (order, pairing, stability) ==")
        proc = subprocess.run([corr_bin], capture_output=True, text=True, cwd=HERE)
        sys.stdout.write("".join("  " + ln + "\n" for ln in proc.stdout.splitlines()))
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            failures.append("edge-case harness")

        # ---- 3. performance, single threaded ------------------------------
        print("== performance (median of %d, single thread) ==" % REPEATS)
        print("  accepted if impl <= %.0f%% of reference on bulk variants"
              % (PERF_RATIO * 100))
        for kind in BULK_VARIANTS:
            ref_ms = parse(run(ref_bin, [kind, 17, REPEATS]))[2]
            impl_ms = parse(run(impl_bin, [kind, 17, REPEATS]))[2]
            ratio = impl_ms / ref_ms if ref_ms > 0 else float("inf")
            verdict = "PASS" if ratio <= PERF_RATIO else "FAIL"
            print("  variant=%d reference=%.3f ms  impl=%.3f ms  ratio=%.3f  %s"
                  % (kind, ref_ms, impl_ms, ratio, verdict))
            if ratio > PERF_RATIO:
                failures.append("performance variant=%d ratio=%.3f" % (kind, ratio))

        print()
        if failures:
            print("RESULT: FAIL")
            for f in failures:
                print("  - " + f)
            return 1
        print("RESULT: PASS")
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
