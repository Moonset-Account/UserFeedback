#!/usr/bin/env python3
"""Local verification entry point.

Compiles the reference implementation shipped with the task (N25.cpp) and the
O(n) solution under src/, then checks:

  1. edge/structure tests against an in-process brute-force walk;
  2. bit-for-bit output agreement with the reference on every graph variant
     and several seeds (fingerprint plus printed values);
  3. timing: median processing time of the solution must stay at or below
     20% of the reference median on the same machine and inputs.

Exits with a non-zero status when any check fails.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
BUILD = ROOT / "build"
REFERENCE = ROOT / "N25.cpp"

CXX = os.environ.get("CXX", "c++")
CXXFLAGS = ["-O2", "-std=c++17", "-Wall", "-Wextra"]
TIME_RATIO_LIMIT = 0.20
TIMING_REPEATS = 7

failures = []


def note_fail(message):
    failures.append(message)
    print(f"  [FAIL] {message}")


def run(cmd):
    proc = subprocess.run(
        [str(x) for x in cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    return proc


def compile_binary(source, output):
    cmd = [CXX, *CXXFLAGS, str(source), "-o", str(output)]
    proc = run(cmd)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"compilation failed: {' '.join(cmd)}")
    print(f"compiled {source.relative_to(ROOT)} -> {output.relative_to(ROOT)}")


def bench_tokens(proc, label):
    if proc.returncode != 0:
        note_fail(f"{label} exited with {proc.returncode}: {proc.stderr.strip()}")
        return None
    lines = proc.stdout.strip().splitlines()
    if not lines:
        note_fail(f"{label} produced no output")
        return None
    parts = lines[0].split()
    if len(parts) < 3:
        note_fail(f"{label} malformed benchmark line: {lines[0]!r}")
        return None
    return parts


def main():
    if not REFERENCE.exists():
        raise SystemExit(f"missing reference source: {REFERENCE}")
    if shutil.which(CXX) is None:
        raise SystemExit(f"no C++ compiler found: {CXX}")

    BUILD.mkdir(exist_ok=True)
    ref_bin = BUILD / "N25_ref"
    sol_bin = BUILD / "solution"
    edge_bin = BUILD / "edge_tests"

    print("== build ==")
    compile_binary(REFERENCE, ref_bin)
    compile_binary(SRC / "solution.cpp", sol_bin)
    compile_binary(SRC / "edge_tests.cpp", edge_bin)

    print("\n== edge tests (brute-force ground truth) ==")
    proc = run([edge_bin])
    sys.stdout.write(proc.stdout)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        note_fail("edge test binary reported failures")
    else:
        print("edge tests passed")

    print("\n== functional agreement with reference ==")
    seeds = (17, 1, 99, 123456789, 424242)
    for kind in (0, 1, 2):
        for seed in seeds:
            label = f"variant={kind} seed={seed}"
            ref = run([ref_bin, kind, seed, 1])
            sol = run([sol_bin, kind, seed, 1])
            ref_parts = bench_tokens(ref, f"reference {label}")
            sol_parts = bench_tokens(sol, f"solution  {label}")
            if ref_parts is None or sol_parts is None:
                continue
            if ref_parts[:2] != sol_parts[:2]:
                note_fail(
                    f"{label}: fingerprint mismatch reference={ref_parts[:2]} "
                    f"solution={sol_parts[:2]}"
                )
            else:
                print(f"  ok {label}: size={sol_parts[0]} fingerprint={sol_parts[1]}")

    print("\n== full printed value comparison ==")
    # Timing differs between binaries, so compare every printed token except
    # the millisecond field on the benchmark header line.
    def comparable(text):
        lines = text.splitlines()
        head = lines[0].split()
        lines[0] = " ".join(head[:2])
        return "\n".join(lines)

    # Variant 0 is small enough for 'all' (every pair printed).
    for mode, kinds in (("all", (0,)), ("values", (1, 2))):
        for kind in kinds:
            ref = run([ref_bin, kind, 17, 1, mode])
            sol = run([sol_bin, kind, 17, 1, mode])
            if comparable(ref.stdout) != comparable(sol.stdout):
                note_fail(
                    f"mode={mode} kind={kind}: printed values differ\n"
                    f"    ref={comparable(ref.stdout)!r}\n"
                    f"    sol={comparable(sol.stdout)!r}"
                )
            else:
                print(f"  ok mode={mode} kind={kind}")

    print("\n== timing (median of " f"{TIMING_REPEATS} runs, milliseconds) ==")
    print(f"  enforced limit on the 46k variants: solution <= {TIME_RATIO_LIMIT:.0%} "
          "of reference")
    for kind in (0, 1, 2):
        ref = run([ref_bin, kind, 17, TIMING_REPEATS])
        sol = run([sol_bin, kind, 17, TIMING_REPEATS])
        ref_parts = bench_tokens(ref, f"reference timing kind={kind}")
        sol_parts = bench_tokens(sol, f"solution timing kind={kind}")
        if ref_parts is None or sol_parts is None:
            continue
        ref_ms = float(ref_parts[2])
        sol_ms = float(sol_parts[2])
        ratio = sol_ms / ref_ms if ref_ms > 0 else 0.0
        # The 43-node toy graph runs in microseconds, where allocation and
        # clock granularity dominate and the 20% requirement (which targets
        # the 46k workload) is not meaningful. Enforce the ratio only on the
        # full-size variants 1 and 2.
        enforce = kind in (1, 2)
        ok = (not enforce) or ratio <= TIME_RATIO_LIMIT
        status = "ok" if ok else "FAIL"
        tag = "" if enforce else " (toy graph, reported only)"
        print(
            f"  [{status}] kind={kind}{tag}: reference={ref_ms:.4f} ms "
            f"solution={sol_ms:.4f} ms ratio={ratio:.4f}"
        )
        if enforce and ratio > TIME_RATIO_LIMIT:
            note_fail(f"kind={kind} timing ratio {ratio:.4f} exceeds {TIME_RATIO_LIMIT}")

    print("\n== summary ==")
    if failures:
        print(f"{len(failures)} check(s) failed")
        for message in failures:
            print(f"  - {message}")
        return 1
    print("all verification checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
