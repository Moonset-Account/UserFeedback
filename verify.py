#!/usr/bin/env python3
"""Local verification entry point for the weighted-interval-scheduling solution.

Run with:  /usr/local/bin/python3 verify.py

It builds the published reference (N27.cpp) and the implementation
(solution.cpp), then checks:

  1. full-output equality with the reference on the generated workloads
     (n = 40 and n = 17000) for several seeds, including a fingerprint check;
  2. exact agreement with an exhaustive brute force on small random
     instances that stress touching endpoints, equal end instants,
     zero / negative gains, duplicate and nested windows;
  3. closed-form counts (mod 1e9+7) on hand-built adversarial instances;
  4. the runtime budget: single-threaded median run time must be at most
     1/8 of the reference baseline measured on the same machine.

Exit status is non-zero if any check fails.  Observed values are printed.
"""

import itertools
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile

MOD = 1000000007
ROOT = os.path.dirname(os.path.abspath(__file__))
REF_SRC = os.path.join(ROOT, "N27.cpp")
SOL_SRC = os.path.join(ROOT, "solution.cpp")

failures = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (("  " + detail) if detail else ""))
    if not ok:
        failures.append(name)


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def build(src, out):
    candidates = [["clang++"], ["g++"]]
    last = ""
    for cc in candidates:
        if shutil.which(cc[0]) is None:
            continue
        cmd = cc + ["-O2", "-std=c++17", "-o", out, src]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode == 0:
            return True
        last = p.stderr
    print("build failed for", src, last[-2000:])
    return False


tmpdir = tempfile.mkdtemp(prefix="verify_n27_")
ref_bin = os.path.join(tmpdir, "ref")
sol_bin = os.path.join(tmpdir, "sol")

print("== build ==")
ok_build = build(REF_SRC, ref_bin) and build(SOL_SRC, sol_bin)
check("build reference and solution", ok_build)
if not ok_build:
    sys.exit(1)


def run(binary, args, stdin_text=None):
    p = subprocess.run([binary] + args, capture_output=True, text=True,
                       input=stdin_text, timeout=600)
    if p.returncode != 0:
        raise RuntimeError("binary %s %s exited %d: %s" %
                           (binary, args, p.returncode, p.stderr[-800:]))
    return p.stdout


def parse_header(out):
    parts = out.split()
    return int(parts[0]), int(parts[1]), float(parts[2]), parts[3:]


def solve_stdin(windows):
    text = "%d\n" % len(windows)
    text += "".join("%d %d %d\n" % w for w in windows)
    out = run(sol_bin, ["--stdin", "dump"], stdin_text=text)
    head = out.split("\n", 1)
    vals = [int(x) for x in head[1].split()] if len(head) > 1 else []
    return vals


# --------------------------------------------------------------------------
# exhaustive brute force (small n)
# --------------------------------------------------------------------------
def compatible(p, q):
    return p[1] <= q[0] or q[1] <= p[0]


def brute(windows):
    n = len(windows)
    res = []
    for i in range(n):
        best = None
        count = 0
        others = [j for j in range(n) if j != i]
        for r in range(len(others) + 1):
            for sub in itertools.combinations(others, r):
                good = True
                for x in range(len(sub)):
                    p = sub[x]
                    if not (windows[p][1] <= windows[i][0] or
                            windows[i][1] <= windows[p][0]):
                        good = False
                        break
                    for y in range(x + 1, len(sub)):
                        if not compatible(windows[p], windows[sub[y]]):
                            good = False
                            break
                    if not good:
                        break
                if not good:
                    continue
                total = windows[i][2] + sum(windows[p][2] for p in sub)
                if best is None or total > best:
                    best, count = total, 1
                elif total == best:
                    count += 1
        res.append(best)
        res.append(count % MOD)
    return res


print("\n== exhaustive differential (small instances) ==")
rng = random.Random(20261212)
cases = 0
mismatch_examples = []
for trial in range(260):
    n = rng.randint(1, 9)
    windows = []
    for _ in range(n):
        kind = rng.random()
        if kind < 0.25:                       # touching / chained intervals
            a = rng.randint(0, 6)
            b = a + rng.randint(1, 2)
        elif kind < 0.45:                     # duplicates of an existing one
            if windows:
                src = rng.choice(windows)
                a, b = src[0], src[1]
            else:
                a = rng.randint(0, 4)
                b = a + rng.randint(1, 3)
        elif kind < 0.6:                      # nested inside a long window
            a = rng.randint(1, 4)
            b = a + rng.randint(1, 2)
            windows.append((0, 9, rng.choice([0, 0, 1, -3])))
        else:
            a = rng.randint(0, 7)
            b = a + rng.randint(1, 5)
        gain = rng.choice([0, 0, 0, 1, 2, -1, -5, 7])
        windows.append((a, b, gain))
    expected = brute(windows)
    got = solve_stdin(windows)
    cases += 1
    if got != expected:
        if len(mismatch_examples) < 3:
            mismatch_examples.append((windows, expected, got))
check("exhaustive differential on %d random small instances" % cases,
      not mismatch_examples,
      "" if not mismatch_examples else repr(mismatch_examples[0]))

# --------------------------------------------------------------------------
# closed-form / hand-built edge instances
# --------------------------------------------------------------------------
print("\n== structured edge instances ==")

# 1. single window
check("n=1", solve_stdin([(5, 9, -4)]) == [-4, 1])

# 2. all windows mutually disjoint, all zero gain -> every subset optimal
n = 3000
chain = [(3 * i, 3 * i + 1, 0) for i in range(n)]
got = solve_stdin(chain)
want = []
for i in range(n):
    want += [0, pow(2, n - 1, MOD)]
check("3000 disjoint zero-gain windows: count = 2^(n-1) mod p", got == want)

# 3. touching endpoints are compatible: unit windows [i, i+1)
n = 400
touch = [(i, i + 1, 1) for i in range(n)]
got = solve_stdin(touch)
want = []
for i in range(n):
    want += [n, 1]
check("chained touching windows [i,i+1) all fit together", got == want)

# 4. identical windows conflict with each other
same = [(2, 5, 0)] * 500
got = solve_stdin(same)
check("500 identical zero-gain windows: one chosen at a time", got == [0, 1] * 500)

# 5. a long window swallowing everything: nested windows conflict
nested = [(0, 100, 5)] + [(i, i + 1, 3) for i in range(50)]
got = solve_stdin(nested)
best_inside = 50 * 3
check("nested windows: outer conflicts with all inner, inner chain is compatible",
      got[0:2] == [5, 1] and got[2:] == [best_inside, 1] * 50,
      repr(got[:4]))

# 6. all gains strictly negative: forced window still counted, others skipped
neg = [(0, 2, -1), (2, 3, -7), (3, 9, -2)]
got = solve_stdin(neg)
check("all-negative gains", got == brute(neg), repr(got))

# 7. zero-gain windows sandwiched around a forced positive window
mixed = [(0, 1, 0), (1, 2, 4), (2, 3, 0), (3, 4, 0)]
got = solve_stdin(mixed)
check("zero-gain neighbours around forced window", got == brute(mixed), repr(got))

# --------------------------------------------------------------------------
# full-vector agreement with a direct transcription of the reference DP
# --------------------------------------------------------------------------
def reference_replica(windows):
    """Literal O(n^2) transcription of N27.cpp's make_work() sweeps."""
    n = len(windows)

    def sweep(rows):
        order = sorted(range(n), key=lambda k: (rows[k][1], rows[k][3]))
        rows = [rows[k] for k in order]
        ends = []
        score = [0] * (n + 1)
        ways = [1] * (n + 1)
        prior = [None] * n
        for i in range(n):
            a, _, g, idx = rows[i]
            j = 0
            for k in range(i):
                if ends[k] <= a:
                    j = k + 1
            prior[idx] = (score[j], ways[j])
            take = score[j] + g
            score[i + 1] = max(score[i], take)
            ways[i + 1] = ((ways[i] if score[i] == score[i + 1] else 0) +
                           (ways[j] if take == score[i + 1] else 0)) % MOD
            ends.append(rows[i][1])
        return prior

    rows = [(a, b, g, i) for i, (a, b, g) in enumerate(windows)]
    left = sweep(rows)
    right = sweep([(-b, -a, g, i) for (a, b, g, i) in rows])
    out = []
    for i in range(n):
        out += [left[i][0] + windows[i][2] + right[i][0],
                left[i][1] * right[i][1] % MOD]
    return out


print("\n== full-vector agreement with reference DP transcription ==")
rng2 = random.Random(555)
full_ok = True
for trial in range(6):
    n = 700
    windows = []
    for _ in range(n):
        a = rng2.randint(0, 120)
        d = rng2.randint(1, 30)
        g = 0 if rng2.random() < 0.35 else rng2.randint(-6, 8)
        windows.append((a, a + d, g))
    expected = reference_replica(windows)
    got = solve_stdin(windows)
    if got != expected:
        full_ok = False
        diff = next(i for i in range(len(expected)) if expected[i] != got[i])
        print("  mismatch at entry %d: expected %d got %d" %
              (diff, expected[diff], got[diff]))
check("full 2n-entry equality with reference DP on 6 x n=700 instances", full_ok)

# --------------------------------------------------------------------------
# agreement with the published reference on generated workloads
# --------------------------------------------------------------------------
print("\n== full-output agreement with N27.cpp reference ==")
# The published driver folds every answer into a 64-bit fingerprint over the
# whole result vector and prints the first 12 values, so matching count +
# fingerprint + prefix pins down the complete answer vector.
seeds = [17, 1, 2, 42, 2026, 999983, 123456789]
all_ok = True
for variant, label in ((0, "n=40"), (1, "n=17000")):
    for seed in seeds:
        ref_hdr = parse_header(run(ref_bin, [str(variant), str(seed), "1", "values"]))
        sol_hdr = parse_header(run(sol_bin, [str(variant), str(seed), "1", "values"]))
        ok = ref_hdr[0] == sol_hdr[0] and ref_hdr[1] == sol_hdr[1] \
            and ref_hdr[3] == sol_hdr[3]
        if not ok:
            all_ok = False
            print("  mismatch variant=%d seed=%d ref=%s sol=%s" %
                  (variant, seed, ref_hdr, sol_hdr))
        else:
            print("  %s seed=%-9d entries=%-5d fingerprint=%d prefix=%s" %
                  (label, seed, ref_hdr[0], ref_hdr[1], " ".join(ref_hdr[3][:4])))
check("reference agreement on %d seeds x 2 sizes" % len(seeds), all_ok)

def stable_part(out):
    """Header without the timing column, plus the value prefix."""
    lines = out.strip().split("\n")
    head = lines[0].split()
    return head[0], head[1], lines[1] if len(lines) > 1 else ""


check("deterministic repeated runs",
      stable_part(run(sol_bin, ["1", "17", "3", "values"])) ==
      stable_part(run(sol_bin, ["1", "17", "3", "values"])))

# --------------------------------------------------------------------------
# performance
# --------------------------------------------------------------------------
print("\n== runtime budget (single thread) ==")
ref_times = []
sol_times = []
for seed in (17, 42, 777):
    for _ in range(3):
        h = parse_header(run(ref_bin, ["1", str(seed), "5"]))
        ref_times.append(h[2])
        h = parse_header(run(sol_bin, ["1", str(seed), "5"]))
        sol_times.append(h[2])
ref_med = statistics.median(ref_times)
sol_med = statistics.median(sol_times)
ratio = ref_med / sol_med
print("  reference median %.3f ms, solution median %.3f ms, speedup %.1fx"
      % (ref_med, sol_med, ratio))
check("solution >= 8x faster than reference baseline", ratio >= 8.0,
      "observed %.2fx" % ratio)

print("\n" + ("ALL CHECKS PASSED" if not failures
              else "%d CHECK(S) FAILED: %s" % (len(failures), ", ".join(failures))))
shutil.rmtree(tmpdir, ignore_errors=True)
sys.exit(1 if failures else 0)
