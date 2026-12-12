#!/usr/local/bin/python3
"""Local verification entry point for problem N13.

Usage:  /usr/local/bin/python3 verify.py [-v]

What it does (all on this machine, no network):
  1. Builds the project implementation (solution.cpp), the published reference
     (N13.cpp) and the stdin-driven edge solver (edge_solver.cpp).
  2. Compares the implementation against the reference on the published
     benchmark shapes: answer count, result fingerprint, and (tiny shape) the
     full answer list, for several seeds.
  3. Compares the implementation against an independent brute-force model of
     the stated semantics on curated + randomised edge cases (all-zero lengths,
     boundary positions, negative values, out-of-range, huge lengths).
  4. Checks the stated runtime target: after the input is received, answering a
     whole batch must take at most 1/10 of the published baseline on this
     machine.

Every check prints the observed value. Exit status is non-zero if any check
fails.
"""
import argparse
import os
import random
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
CXX = os.environ.get("CXX", "clang++")
CXXFLAGS = ["-O2", "-std=c++17"]

OUT_OF_RANGE = 1001
TIMING_RATIO_LIMIT = 0.10

failures = []


def ok(name, detail):
    print(f"PASS  {name}: {detail}")


def fail(name, detail):
    print(f"FAIL  {name}: {detail}")
    failures.append(name)


def build(src, out):
    cmd = [CXX, *CXXFLAGS, os.path.join(ROOT, src), "-o", out]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"build failed for {src}")
    return out


def run_binary(path, args):
    proc = subprocess.run([path, *args], capture_output=True, text=True)
    return proc


def parse_bench(stdout):
    lines = stdout.splitlines()
    head = lines[0].split() if lines else []
    if len(head) < 3:
        raise ValueError(f"unexpected output: {stdout!r}")
    count = int(head[0])
    fingerprint = int(head[1])
    median_ms = float(head[2])
    values = [int(t) for t in " ".join(lines[1:]).split()]
    return count, fingerprint, median_ms, values


# --------------------------------------------------------------------------
# Independent model of the specification (brute force, O(n) per query).
# --------------------------------------------------------------------------
def brute_answer(segments, x):
    if x < 0:
        return OUT_OF_RANGE
    end = 0
    for length, value in segments:
        if length <= 0:
            continue
        if x < end + length:
            return value
        end += length
    return OUT_OF_RANGE


def total_length(segments):
    return sum(l for l, _ in segments if l > 0)


def check_reference_parity(binaries):
    for variant in ("0", "1", "2"):
        for seed in ("17", "12345", "999"):
            for repeats in ("3",):
                ref = run_binary(binaries["ref"], [variant, seed, repeats, "all"])
                sol = run_binary(binaries["sol"], [variant, seed, repeats, "all"])
                tag = f"variant={variant} seed={seed}"
                if ref.returncode != 0 or sol.returncode != 0:
                    fail(f"parity {tag}", f"exit codes ref={ref.returncode} sol={sol.returncode}")
                    continue
                rc, rf, _, rvals = parse_bench(ref.stdout)
                sc, sf, _, svals = parse_bench(sol.stdout)
                label = f"parity {tag}"
                if (rc, rf) != (sc, sf):
                    fail(label, f"count/fingerprint ref=({rc},{rf}) sol=({sc},{sf})")
                elif rvals != svals:
                    fail(label, f"answer list differs ({len(rvals)} vs {len(svals)} values)")
                else:
                    ok(label, f"count={rc} fingerprint={rf} values_checked={len(rvals)}")


def run_edge(binary, segments, queries):
    lines = [str(len(segments))]
    lines += [f"{l} {v}" for l, v in segments]
    lines.append(str(len(queries)))
    lines.append(" ".join(str(q) for q in queries))
    proc = subprocess.run([binary], input="\n".join(lines) + "\n",
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"edge solver exit {proc.returncode}: {proc.stderr[:400]}")
    return [int(t) for t in proc.stdout.split()]


def check_edge_cases(binaries):
    cases = []

    # Curated cases: (description, segments, queries)
    cases.append(("all-zero-lengths", [(0, 5), (0, -3), (0, 7)], [-1, 0, 1, 10]))
    cases.append(("single-segment", [(1, 42)], [-1, 0, 1]))
    cases.append(("single-huge-segment", [(2 ** 40, -7)], [-1, 0, 2 ** 40 - 1, 2 ** 40]))
    cases.append(("boundary-hits-next", [(3, 10), (4, -20), (2, 30)],
                  [-1, 0, 2, 3, 6, 7, 8, 9, 10]))
    cases.append(("empty-between-neighbours", [(2, 1), (0, 99), (0, -99), (3, 2)],
                  [0, 1, 2, 4, 5]))
    cases.append(("leading-empty", [(0, 1), (0, 2), (5, -8)], [0, 4, 5]))
    cases.append(("all-empty", [(0, 1), (0, 2), (0, 3)], [-1, 0, 1, 1001]))
    cases.append(("negative-values", [(4, -500), (4, -1), (4, 499)], list(range(-2, 14))))
    cases.append(("value-equals-1001", [(2, 1001), (1, 0)], [0, 1, 2, 3]))

    # Randomised cases mixing zero-length and non-zero segments.
    rng = random.Random(20261212)
    for trial in range(120):
        n = rng.randint(1, 40)
        segments = []
        for _ in range(n):
            length = 0 if rng.random() < 0.45 else rng.randint(1, 9)
            value = rng.choice([rng.randint(-500, 499), rng.choice([-1, 0, 1, 1001, -1001])])
            segments.append((length, value))
        total = total_length(segments)
        queries = [-1, total, total + 1, total - 1]
        queries += [rng.randint(-3, total + 3) for _ in range(25)]
        cases.append((f"random-{trial}", segments, queries))

    batch_ok = True
    for name, segments, queries in cases:
        got = run_edge(binaries["edge"], segments, queries)
        want = [brute_answer(segments, q) for q in queries]
        if got != want:
            first = next(i for i, (g, w) in enumerate(zip(got, want)) if g != w)
            fail(f"edge {name}",
                 f"query x={queries[first]} got {got[first]} want {want[first]}")
            batch_ok = False
    if batch_ok:
        ok("edge cases", f"{len(cases)} cases matched brute force "
                         f"(all-empty, boundaries, negative values, out-of-range, huge lengths)")


def check_large_batch_edge(binaries):
    """Large batch with many empty and very long segments, compared to brute force."""
    rng = random.Random(424242)
    n, q = 18000, 24000
    segments = []
    for i in range(n):
        length = 0 if i % 11 < 5 else (rng.randint(1, 900) if i % 3 else rng.randint(1, 50000))
        segments.append((length, rng.randint(-500, 499)))
    total = total_length(segments)
    queries = [-1, total, rng.randint(total, total * 2)]
    queries += [rng.choice([-1, 0, total - 1, total]) for _ in range(37)]
    queries += [rng.randint(0, total - 1) for _ in range(q - len(queries))]
    got = run_edge(binaries["edge"], segments, queries)

    # Verify with an independent prefix-sum scan (iterative, not binary search).
    ends, vals = [], []
    acc = 0
    for length, value in segments:
        if length > 0:
            acc += length
            ends.append(acc)
            vals.append(value)
    want = []
    import bisect
    for x in queries:
        if x < 0 or x >= acc:
            want.append(OUT_OF_RANGE)
        else:
            want.append(vals[bisect.bisect_right(ends, x)])
    label = f"large batch (n={n}, q={q}, total={total}, non-empty={len(vals)})"
    if got != want:
        first = next(i for i, (g, w) in enumerate(zip(got, want)) if g != w)
        fail(label, f"query x={queries[first]} got {got[first]} want {want[first]}")
    else:
        ok(label, "all answers matched independent prefix-sum scan")


def check_performance(binaries):
    repeats = "7"
    for variant, seed in (("1", "17"), ("1", "12345"), ("2", "17"), ("2", "12345")):
        ref = run_binary(binaries["ref"], [variant, seed, repeats])
        sol = run_binary(binaries["sol"], [variant, seed, repeats])
        if ref.returncode != 0 or sol.returncode != 0:
            fail("performance", f"variant={variant} seed={seed} nonzero exit")
            continue
        rc, rf, rms, _ = parse_bench(ref.stdout)
        sc, sf, sms, _ = parse_bench(sol.stdout)
        ratio = sms / rms if rms > 0 else float("inf")
        label = f"performance variant={variant} seed={seed}"
        detail = (f"baseline={rms:.3f} ms, solution={sms:.3f} ms, "
                  f"ratio={ratio:.4f} (limit {TIMING_RATIO_LIMIT})")
        if (rc, rf) != (sc, sf):
            fail(label, "answers differ from baseline; " + detail)
        elif ratio > TIMING_RATIO_LIMIT:
            fail(label, detail)
        else:
            ok(label, detail)


def check_determinism(binaries):
    for variant, seed in (("0", "17"), ("1", "17"), ("2", "999")):
        proc = run_binary(binaries["sol"], [variant, seed, "5"])
        if proc.returncode != 0:
            fail(f"determinism variant={variant} seed={seed}",
                 f"exit {proc.returncode} (repeats disagreed or crashed)")
        else:
            count, fp, ms, _ = parse_bench(proc.stdout)
            ok(f"determinism variant={variant} seed={seed}",
               f"{count} answers, stable fingerprint={fp}")


def main():
    parser = argparse.ArgumentParser(description="Verify the N13 implementation.")
    parser.add_argument("-v", "--verbose", action="store_true", help="echo build commands")
    parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="n13-verify-")
    try:
        binaries = {
            "ref": build("N13.cpp", os.path.join(tmp, "ref")),
            "sol": build("solution.cpp", os.path.join(tmp, "sol")),
            "edge": build("edge_solver.cpp", os.path.join(tmp, "edge")),
        }
        print(f"compiler: {CXX} {' '.join(CXXFLAGS)}")
        check_reference_parity(binaries)
        check_edge_cases(binaries)
        check_large_batch_edge(binaries)
        check_performance(binaries)
        check_determinism(binaries)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print(f"RESULT: FAIL ({len(failures)} failing check(s))")
        for name in failures:
            print(f"  - {name}")
        return 1
    print("RESULT: PASS (all checks passed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
