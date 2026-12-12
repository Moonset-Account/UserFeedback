#!/usr/bin/env python3
"""Local verification entry point for the N19 task.

Builds the reference binary (N19.cpp, the unmodified public material) and the
solution binary (solution.cpp), then:

  1. Cross-checks that for each benchmark kind and several seeds the solution
     reproduces the reference's output *fingerprint* (an order-sensitive hash
     of the full 22000-element answer vector) -- i.e. every returned score
     matches exactly, in the original query order.
  2. Runs an independent boundary/correctness tester (tester_core.cpp) that
     compares the k-th-of-two routine against a naive stable merge over
     ~180k cases (empty windows, equal values across arrays, heavy duplicates,
     every valid rank, nonzero window offsets).
  3. Measures single-threaded wall time of both binaries and asserts the
     solution is at least 15x faster than the reference ("within one
     fifteenth of the benchmark" -> solution <= ref_time / 15).

Prints observed values.  Exits nonzero if any check fails.
Run as:  /usr/local/bin/python3 verify.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CXX = os.environ.get("CXX", "clang++")

# Both binaries are built with the same plain -O2 flags so the 15x timing
# requirement is measured fairly; the reference in particular is not given
# any flags that would change its benchmark timing.
REF_FLAGS = ["-O2", "-std=c++17"]
SOL_FLAGS = ["-O2", "-std=c++17"]

SPEEDUP_REQUIRED = 15.0

# (kind, seed) combinations exercised for fingerprint agreement and timing.
CASES = [
    (0, 17),
    (0, 99),
    (1, 17),
    (1, 99),
    (1, 12345),
    (2, 17),
    (2, 99),
    (2, 12345),
]

# Cases whose reference run is expensive; also used for the timing ratio.
TIMING_CASES = [(1, 17), (1, 99), (2, 17), (2, 99), (2, 12345)]


def build(src, out, flags):
    cmd = [CXX] + flags + ["-o", out, src]
    proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(f"BUILD FAILED for {src}\n{proc.stdout}\n{proc.stderr}\n")
        sys.exit(2)


def run_binary(path, args):
    proc = subprocess.run([path] + args, cwd=HERE, capture_output=True, text=True)
    return proc


def parse_summary(stdout):
    """Parse '<size> <fingerprint> <ms> [<fast_ms>]' and optional value line."""
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        return None
    head = lines[0].split()
    size = int(head[0])
    fp = int(head[1])
    ms = float(head[2])
    values = None
    if len(lines) > 1:
        values = [int(x) for x in lines[1].split()]
    return size, fp, ms, values


def main():
    ok = True
    report = []

    ref_bin = os.path.join(HERE, "ref_N19")
    sol_bin = os.path.join(HERE, "sol_N19")
    tester_bin = os.path.join(HERE, "test_core")

    build(os.path.join(HERE, "N19.cpp"), ref_bin, REF_FLAGS)
    build(os.path.join(HERE, "solution.cpp"), sol_bin, SOL_FLAGS)
    build(os.path.join(HERE, "tester_core.cpp"), tester_bin, SOL_FLAGS)

    # ---- 1. Independent boundary tester -------------------------------------
    proc = subprocess.run([tester_bin], cwd=HERE, capture_output=True, text=True)
    report.append(f"[boundary-tester] {proc.stdout.strip()} (exit={proc.returncode})")
    if proc.returncode != 0 or "mismatches=0" not in proc.stdout:
        ok = False

    # ---- 2. Fingerprint agreement (full answer vector, original order) ------
    fp_all_ok = True
    for kind, seed in CASES:
        r_ref = run_binary(ref_bin, [str(kind), str(seed), "3", "all"])
        r_sol = run_binary(sol_bin, [str(kind), str(seed), "3", "all"])
        if r_ref.returncode != 0 or r_sol.returncode != 0:
            report.append(f"[fingerprint kind={kind} seed={seed}] binary exit "
                          f"ref={r_ref.returncode} sol={r_sol.returncode}")
            fp_all_ok = False
            continue
        p_ref = parse_summary(r_ref.stdout)
        p_sol = parse_summary(r_sol.stdout)
        same_size = p_ref[0] == p_sol[0]
        same_fp = p_ref[1] == p_sol[1]
        same_vals = (p_ref[3] is None or p_sol[3] is None or p_ref[3] == p_sol[3])
        # 'all' with full length: compare complete vectors element-wise.
        if p_ref[3] is not None and p_sol[3] is not None:
            same_vals = p_ref[3] == p_sol[3]
        good = same_size and same_fp and same_vals
        report.append(
            f"[fingerprint kind={kind} seed={seed}] size={p_sol[0]} "
            f"ref_fp={p_ref[1]} sol_fp={p_sol[1]} "
            f"size_match={same_size} fp_match={same_fp} values_match={same_vals}"
        )
        if not good:
            fp_all_ok = False
    if not fp_all_ok:
        ok = False

    # ---- 3. Timing ratio ----------------------------------------------------
    ratios = []
    for kind, seed in TIMING_CASES:
        r_ref = run_binary(ref_bin, [str(kind), str(seed), "5"])
        r_sol = run_binary(sol_bin, [str(kind), str(seed), "5"])
        if r_ref.returncode != 0 or r_sol.returncode != 0:
            report.append(f"[timing kind={kind} seed={seed}] binary exit "
                          f"ref={r_ref.returncode} sol={r_sol.returncode}")
            ok = False
            continue
        p_ref = parse_summary(r_ref.stdout)
        p_sol = parse_summary(r_sol.stdout)
        ratio = p_ref[2] / p_sol[2] if p_sol[2] > 0 else float("inf")
        ratios.append(ratio)
        report.append(
            f"[timing kind={kind} seed={seed}] ref={p_ref[2]:.3f}ms "
            f"sol={p_sol[2]:.3f}ms speedup={ratio:.1f}x"
        )
        if ratio < SPEEDUP_REQUIRED:
            ok = False

    if ratios:
        report.append(
            f"[timing summary] min_speedup={min(ratios):.1f}x "
            f"required>={SPEEDUP_REQUIRED:.0f}x fp_ok={fp_all_ok}"
        )

    print("\n".join(report))

    # Clean up built binaries so the working tree stays tidy.
    for b in (ref_bin, sol_bin, tester_bin):
        try:
            os.remove(b)
        except OSError:
            pass

    if not ok:
        print("VERIFY FAILED", file=sys.stderr)
        return 1
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
