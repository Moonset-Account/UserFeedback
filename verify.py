#!/usr/bin/env python3
"""Local verification entry point for the N01 workload.

Usage:
    /usr/local/bin/python3 verify.py [--quick]

It builds the published reference N01.cpp together with this project's
implementation, then checks, on this machine and only with local processes:

  1. every one of the 168000 signed readings of the full workload (and the
     128 readings of the smoke variant) is identical to the reference for
     several seeds -- each replacement and the final result assembly included;
  2. the command-line contract (count / fingerprint / median, optional values
     line) matches the reference exactly;
  3. the implementation is deterministic across repeated runs;
  4. adversarial cases (stamps crossing the grid edge, repeated replacement of
     one slot, negative old contributions, degenerate rectangles) agree with a
     straight reference-style solver;
  5. the single-threaded time, replacement updates plus result assembly
     included, is at most one sixth of the reference's median on this machine.

Exit status is non-zero if any check fails.
"""

import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
REF_SRC = os.path.join(ROOT, "N01.cpp")
SOLUTION_SRC = os.path.join(ROOT, "solution.cpp")
FUZZ_SRC = os.path.join(ROOT, "tools", "fuzz.cpp")
DUMP_REF_SRC = os.path.join(ROOT, "tools", "dump_ref.cpp")
DUMP_FAST_SRC = os.path.join(ROOT, "tools", "dump_fast.cpp")

FULL_SIZE = 320
FULL_READINGS = 168000
SPEED_DENOMINATOR = 6.0

failures = []


def fail(msg):
    failures.append(msg)
    print("  FAIL: " + msg)


def ok(msg):
    print("  ok:   " + msg)


def find_compiler():
    for cand in (os.environ.get("CXX"), "clang++", "g++"):
        if cand and shutil.which(cand):
            return cand
    return None


def build(cxx, src, out, extra=()):
    cmd = [cxx, "-O2", "-std=c++17", "-I", ROOT] + list(extra) + [src, "-o", out]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr)
        raise SystemExit("build failed: %s" % " ".join(cmd))
    return out


def run(binary, args, timeout=300):
    proc = subprocess.run([binary] + list(args), capture_output=True, text=True,
                          timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("%s %s exited %d: %s" %
                           (binary, args, proc.returncode, proc.stderr[-2000:]))
    return proc.stdout


def parse_summary(text):
    lines = text.strip().splitlines()
    if not lines:
        raise ValueError("empty output")
    head = lines[0].split()
    if len(head) != 3:
        raise ValueError("expected 3 numbers on the first line, got %r" % lines[0])
    return int(head[0]), int(head[1]), float(head[2]), lines


def read_readings(binary, kind, seed):
    text = run(binary, [str(kind), str(seed)])
    lines = text.splitlines()
    count = int(lines[0])
    values = [int(v) for v in lines[1:]]
    if len(values) != count:
        raise ValueError("dump announced %d readings but produced %d" %
                         (count, len(values)))
    return values


def main():
    quick = "--quick" in sys.argv

    cxx = find_compiler()
    if not cxx:
        raise SystemExit("no C++ compiler found (looked for $CXX, clang++, g++)")
    print("compiler: %s" % cxx)
    for src in (REF_SRC, SOLUTION_SRC, FUZZ_SRC, DUMP_REF_SRC, DUMP_FAST_SRC):
        if not os.path.exists(src):
            raise SystemExit("missing source: %s" % src)

    workdir = tempfile.mkdtemp(prefix="n01verify-")
    try:
        print("building...")
        ref_bin = build(cxx, REF_SRC, os.path.join(workdir, "ref"))
        sol_bin = build(cxx, SOLUTION_SRC, os.path.join(workdir, "solution"))
        dump_ref = build(cxx, DUMP_REF_SRC, os.path.join(workdir, "dump_ref"))
        dump_fast = build(cxx, DUMP_FAST_SRC, os.path.join(workdir, "dump_fast"))
        fuzz_bin = build(cxx, FUZZ_SRC, os.path.join(workdir, "fuzz"))

        # ---- 1. command-line contract on the smoke and full variants -------
        print("\n[1] output contract")
        seeds = [17, 1, 2, 3] if quick else [17, 1, 2, 3, 4, 5, 6, 7]
        for kind, expected_count in ((0, 128), (1, FULL_READINGS)):
            ref_out = run(ref_bin, [str(kind), "17", "3", "values"])
            sol_out = run(sol_bin, [str(kind), "17", "3", "values"])
            ref_lines = ref_out.strip().splitlines()
            sol_lines = sol_out.strip().splitlines()
            ref_head = ref_lines[0].split()
            sol_head = sol_lines[0].split()
            if sol_head[0] != ref_head[0]:
                fail("kind=%d count %s != reference %s" %
                     (kind, sol_head[0], ref_head[0]))
            elif int(sol_head[0]) != expected_count:
                fail("kind=%d count %s != expected %d" %
                     (kind, sol_head[0], expected_count))
            else:
                ok("kind=%d count = %d readings" % (kind, expected_count))
            if sol_head[1] != ref_head[1]:
                fail("kind=%d fingerprint %s != reference %s" %
                     (kind, sol_head[1], ref_head[1]))
            else:
                ok("kind=%d fingerprint matches reference (%s)" %
                   (kind, sol_head[1]))
            if len(sol_lines) != 2 or sol_lines[1] != ref_lines[1]:
                fail("kind=%d printed values line differs from reference" % kind)
            else:
                ok("kind=%d printed leading values match reference" % kind)
            plain = run(sol_bin, [str(kind), "17", "1"])
            if len(plain.strip().splitlines()) != 1:
                fail("kind=%d produced extra lines without 'values'" % kind)
            else:
                ok("kind=%d prints a single summary line by default" % kind)

        # ---- 2. every reading against the real reference -------------------
        print("\n[2] all readings vs the published reference N01.cpp")
        for kind in (0, 1):
            total = 0
            for seed in seeds:
                ref_vals = read_readings(dump_ref, kind, seed)
                sol_vals = read_readings(dump_fast, kind, seed)
                if len(ref_vals) != len(sol_vals):
                    fail("kind=%d seed=%d length %d != %d" %
                         (kind, seed, len(sol_vals), len(ref_vals)))
                    continue
                bad = next((i for i, (a, b) in enumerate(zip(ref_vals, sol_vals))
                            if a != b), None)
                if bad is not None:
                    fail("kind=%d seed=%d reading %d: %d != reference %d" %
                         (kind, seed, bad, sol_vals[bad], ref_vals[bad]))
                else:
                    total += len(ref_vals)
            if kind == 1 and total and total % FULL_READINGS == 0:
                ok("%d seeds x %d readings identical (%d signed readings)" %
                   (len(seeds), FULL_READINGS, total))
            elif kind == 0 and total:
                ok("%d seeds x 128 readings identical (smoke variant)" % len(seeds))

        # ---- 3. determinism ------------------------------------------------
        print("\n[3] determinism")
        for kind in (0, 1):
            outs = {run(sol_bin, [str(kind), "17", "4"]).split()[1] for _ in range(3)}
            if len(outs) != 1:
                fail("kind=%d fingerprint varies between runs" % kind)
            else:
                ok("kind=%d reproducible across runs" % kind)

        # ---- 4. adversarial differential cases -----------------------------
        print("\n[4] adversarial replacement / grid-edge cases")
        fuzz_out = run(fuzz_bin, [])
        if "all differential cases passed" not in fuzz_out:
            fail("differential harness reported: %s" % fuzz_out.strip())
        else:
            ok("edge-crossing, repeated-replacement, negative-old-value and "
               "degenerate cases all match the reference-style solver")

        # ---- 5. single-threaded speed --------------------------------------
        print("\n[5] single-threaded speed (replacement updates + assembly)")
        repeats = 3 if quick else 7
        ref_ms = []
        sol_ms = []
        for _ in range(3 if quick else 5):
            ref_ms.append(parse_summary(run(ref_bin, ["1", "17", str(repeats)]))[2])
            sol_ms.append(parse_summary(run(sol_bin, ["1", "17", str(repeats)]))[2])
        ref_med = statistics.median(ref_ms)
        sol_med = statistics.median(sol_ms)
        ratio = sol_med / ref_med if ref_med > 0 else float("inf")
        print("       reference median: %.3f ms" % ref_med)
        print("       solution  median: %.3f ms" % sol_med)
        print("       ratio: %.4f (limit %.4f = 1/%.0f)" %
              (ratio, 1.0 / SPEED_DENOMINATOR, SPEED_DENOMINATOR))
        if ratio > 1.0 / SPEED_DENOMINATOR:
            fail("solution is %.3fs of the reference (%.4f), above the 1/%.0f "
                 "limit" % (sol_med, ratio, SPEED_DENOMINATOR))
        else:
            ok("solution runs in %.2f%% of the reference time (%.1fx faster)" %
               (ratio * 100.0, ref_med / sol_med))

        # ---- summary -------------------------------------------------------
        print()
        if failures:
            print("VERIFY FAILED (%d check(s))" % len(failures))
            for f in failures:
                print("  - " + f)
            return 1
        print("VERIFY PASSED")
        return 0
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
