"""Local verification entry point.

Run:  /usr/local/bin/python3 verify.py [--repeats N] [--quick]

Observed values are printed; any failure exits non-zero.

What is checked
---------------
1. Exact scores against the published per-row reference (B03.fixture) across
   several seeds, both tiers, for *both* scoring cores.
2. Exact scores against an independent pure-Python reference (no torch).
3. Edge cases: empty rows, all-empty, all-full, single frame, t == 1, k == 1,
   all-negative paths, zero rows, a 500-frame row.
4. Randomised differential testing against brute-force path enumeration.
5. Performance on the 220 mixed-length tier, on both timing bases:
     - in-process scoring time vs the reference function's own time
     - end-to-end process wall time vs the reference's process wall time
   Both must clear the 6x requirement.
"""

import argparse
import itertools
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time

import numpy as np

import B03
import solution

FAILURES = []
TIER1 = (220, 78, 9)
TIER0 = (7, 8, 4)


def report(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def payload_of(data):
    return {"emissions": data["e"], "transitions": data["tr"],
            "lengths": data["lengths"]}


def ref_torch(data):
    """The published per-row reference, rebuilt from its own fixture values."""
    e, tr, lengths = data["e"], data["tr"], data["lengths"]
    rows = []
    for row, L in zip(e, lengths.tolist()):
        L = max(0, min(int(L), row.shape[0]))
        if L == 0:
            rows.append(0)
            continue
        state = row[0]
        for i in range(1, L):
            state = (state[:, None] + tr).amax(dim=0) + row[i]
        rows.append(int(state.max()))
    return rows


def ref_python(e, tr, lengths):
    """Independent pure-Python reference."""
    e = np.asarray(e).tolist()
    tr = np.asarray(tr).tolist()
    out = []
    for row, L in zip(e, np.asarray(lengths).tolist()):
        L = max(0, min(int(L), len(row)))
        if L == 0:
            out.append(0)
            continue
        state = list(row[0])
        for i in range(1, L):
            nxt = [max(state[s] + tr[s][d] for s in range(len(state)))
                   for d in range(len(state))]
            state = [a + b for a, b in zip(nxt, row[i])]
        out.append(max(state))
    return out


def brute_force(e, tr, lengths):
    """Enumerate every path; tiny shapes only."""
    e = np.asarray(e).tolist()
    tr = np.asarray(tr).tolist()
    out = []
    for row, L in zip(e, np.asarray(lengths).tolist()):
        L = max(0, min(int(L), len(row)))
        if L == 0:
            out.append(0)
            continue
        k = len(row[0])
        best = None
        for path in itertools.product(range(k), repeat=L):
            total = row[0][path[0]]
            for i in range(1, L):
                total += tr[path[i - 1]][path[i]] + row[i][path[i]]
            if best is None or total > best:
                best = total
        out.append(best)
    return out


# ---------------------------------------------------------------- correctness

def check_fixtures():
    print("== exact scores vs published reference ==")
    for tier, seeds in ((0, (17, 3, 101)), (1, (17, 3, 101, 2024))):
        for seed in seeds:
            data, _ = B03.fixture(seed, tier)
            expected = ref_torch(data)
            lens = data["lengths"].tolist()
            empty = sum(1 for L in lens if L == 0)
            for core in ("numpy", "python"):
                got = solution.solve(payload_of(data), core=core)
                report(f"fixture tier={tier} seed={seed} core={core}",
                       got == expected,
                       f"n={len(expected)} empty_rows={empty} "
                       f"first={got[:5]}{'...' if len(got) > 5 else ''}")


def check_independent_reference():
    print("\n== exact scores vs independent pure-Python reference ==")
    for tier, seeds in ((0, (17, 5)), (1, (17, 5))):
        for seed in seeds:
            data, _ = B03.fixture(seed, tier)
            expected = ref_python(data["e"].numpy(), data["tr"].numpy(),
                                  data["lengths"].numpy())
            got = solution.solve(payload_of(data), core="python")
            report(f"independent tier={tier} seed={seed}", got == expected,
                   f"n={len(expected)}")


def check_edge_cases():
    print("\n== edge cases ==")
    rng = np.random.default_rng(0)

    e = rng.integers(-13, 14, (5, 6, 4))
    tr = rng.integers(-4, 5, (4, 4))
    lens = np.array([0, 1, 2, 6, 3])
    exp = brute_force(e, tr, lens)
    for core in ("numpy", "python"):
        got = solution.solve({"emissions": e, "transitions": tr, "lengths": lens},
                             core=core)
        report(f"edge: mixed empty/partial/full ({core})", got == exp,
               f"{got} vs {exp}")

    lens0 = np.zeros(5, dtype=np.int64)
    for core in ("numpy", "python"):
        got = solution.solve({"emissions": e, "transitions": tr, "lengths": lens0},
                             core=core)
        report(f"edge: all rows empty -> zeros ({core})", got == [0] * 5, str(got))

    lensf = np.full(5, 6, dtype=np.int64)
    exp = brute_force(e, tr, lensf)
    for core in ("numpy", "python"):
        got = solution.solve({"emissions": e, "transitions": tr, "lengths": lensf},
                             core=core)
        report(f"edge: all rows full length ({core})", got == exp, f"{got} vs {exp}")

    e1 = rng.integers(-13, 14, (4, 1, 3))
    tr1 = rng.integers(-4, 5, (3, 3))
    lens1 = np.array([0, 1, 1, 0])
    exp = [0 if L == 0 else int(e1[i, 0].max()) for i, L in enumerate(lens1)]
    got = solution.solve({"emissions": e1, "transitions": tr1, "lengths": lens1})
    report("edge: single frame per row, t == 1", got == exp, f"{got} vs {exp}")

    e2 = rng.integers(-13, 14, (3, 7, 1))
    tr2 = np.array([[3]])
    lens2 = np.array([0, 4, 7])
    exp = [0 if L == 0 else int(e2[i, :L, 0].sum()) + 3 * (L - 1)
           for i, L in enumerate(lens2)]
    got = solution.solve({"emissions": e2, "transitions": tr2, "lengths": lens2})
    report("edge: k == 1 closed form", got == exp, f"{got} vs {exp}")

    e3 = np.full((2, 40, 5), -13, dtype=np.int64)
    tr3 = np.full((5, 5), -4, dtype=np.int64)
    lens3 = np.array([1, 40])
    exp = [-13, -13 * 40 + -4 * 39]
    for core in ("numpy", "python"):
        got = solution.solve({"emissions": e3, "transitions": tr3, "lengths": lens3},
                             core=core)
        report(f"edge: all-negative long path ({core})", got == exp, f"{got} vs {exp}")

    got = solution.solve({"emissions": np.zeros((0, 5, 3), dtype=np.int64),
                          "transitions": np.zeros((3, 3), dtype=np.int64),
                          "lengths": np.zeros(0, dtype=np.int64)})
    report("edge: zero rows", got == [], str(got))

    e4 = rng.integers(-13, 14, (1, 500, 6))
    tr4 = rng.integers(-4, 5, (6, 6))
    lens4 = np.array([500])
    exp = ref_python(e4, tr4, lens4)
    for core in ("numpy", "python"):
        got = solution.solve({"emissions": e4, "transitions": tr4, "lengths": lens4},
                             core=core)
        report(f"edge: 500-frame row ({core})", got == exp, f"{got} vs {exp}")

    # lengths beyond t are clipped, not read out of bounds.
    lens_over = np.array([0, 9, 4])
    exp = [0] + [None, None]
    got = solution.solve({"emissions": e[:3], "transitions": tr, "lengths": lens_over})
    exp = ref_python(e[:3], tr, np.minimum(lens_over, 6))
    report("edge: lengths clipped to t", got == exp, f"{got} vs {exp}")

    # Negative lengths behave like empty rows.
    lens_neg = np.array([-3, 1, 2, 6, 3])
    got = solution.solve({"emissions": e, "transitions": tr, "lengths": lens_neg})
    exp = brute_force(e, tr, np.array([0, 1, 2, 6, 3]))
    report("edge: negative lengths -> empty", got == exp, f"{got} vs {exp}")

    # Plain nested lists (the JSON shape) and integer scalars.
    got = solution.solve({"emissions": e.tolist(), "transitions": tr.tolist(),
                          "lengths": lens.tolist()})
    exp = brute_force(e, tr, lens)
    report("edge: plain nested-list payload", got == exp, f"{got} vs {exp}")

    # Zero-frame batches must give zeros from both cores, list or array form.
    zero_cases = [
        ("no rows, list", [], [[1, 2], [3, 4]], []),
        ("no frames, list", [[], [], []], [[1, 2], [3, 4]], [0, 0, 0]),
        ("no frames, array", np.zeros((3, 0, 2), dtype=np.int64),
         np.zeros((2, 2), dtype=np.int64), np.zeros(3, dtype=np.int64)),
    ]
    for label, ze, ztr, zl in zero_cases:
        got = {c: solution.score(ze, ztr, zl, core=c) for c in ("numpy", "python")}
        ok = got["numpy"] == got["python"] and all(v == 0 for v in got["numpy"])
        report(f"edge: {label} (both cores agree)", ok, str(got))


def check_random_diff(count=60):
    print("\n== randomised differential vs brute force ==")
    rng = np.random.default_rng(12345)
    bad = {"numpy": 0, "python": 0}
    for _ in range(count):
        n = int(rng.integers(0, 6))
        t = int(rng.integers(1, 6))
        k = int(rng.integers(1, 5))
        e = rng.integers(-13, 14, (n, t, k))
        tr = rng.integers(-4, 5, (k, k))
        lens = rng.integers(0, t + 1, n)
        exp = brute_force(e, tr, lens)
        for core in ("numpy", "python"):
            got = solution.solve({"emissions": e, "transitions": tr,
                                  "lengths": lens}, core=core)
            if got != exp:
                bad[core] += 1
                print(f"    mismatch core={core} n={n} t={t} k={k} "
                      f"lens={lens.tolist()}: {got} vs {exp}")
    for core in ("numpy", "python"):
        report(f"random differential core={core} ({count} cases)",
               bad[core] == 0, f"{count - bad[core]}/{count} matched")


# ---------------------------------------------------------------- performance

def median_ms(fn, repeats):
    readings = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        fn()
        readings.append((time.perf_counter_ns() - t0) / 1e6)
    return statistics.median(readings), min(readings)


def process_ms(cmd_list, repeats, stdin_bytes=None):
    readings = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        subprocess.run(cmd_list, input=stdin_bytes, capture_output=True,
                       cwd=os.getcwd(), check=True)
        readings.append((time.perf_counter_ns() - t0) / 1e6)
    return statistics.median(readings), min(readings)


def check_performance(repeats=7):
    print("\n== performance (220 mixed-length sequences) ==")
    # --- in-process basis: the delivered API path (core="auto")
    data, _ = B03.fixture(17, 1)
    expected = ref_torch(data)
    print(f"    shape (n, t, k) = {TIER1}, "
          f"empty_rows={sum(1 for L in data['lengths'].tolist() if L == 0)}")
    report("tier=1 exact scores (API, core=auto)",
           solution.solve(payload_of(data)) == expected, f"n={len(expected)}")

    ref_med, ref_min = median_ms(lambda: ref_torch(data), repeats)
    budget = ref_med / 6.0
    print(f"    reference scoring time: median {ref_med:.2f} ms "
          f"(min {ref_min:.2f} ms); budget {budget:.2f} ms")

    med, mn = median_ms(lambda: solution.solve(payload_of(data)), max(repeats, 15))
    report("in-process scoring speed (API, core=auto)", med <= budget,
           f"median {med:.2f} ms (min {mn:.2f} ms) vs budget {budget:.2f} ms "
           f"-> {ref_med / med:.1f}x (need >= 6x)")

    # The pure-Python fallback only runs where numpy is absent; it is checked
    # for exactness above, and here for being at least respectably quick.
    med_py, _ = median_ms(lambda: solution.solve(payload_of(data), core="python"),
                          max(repeats, 7))
    print(f"    note: pure-Python fallback core scores in {med_py:.2f} ms "
          f"({ref_med / med_py:.1f}x reference); it exists for no-numpy hosts")

    # --- end-to-end process basis
    payload = {"emissions": data["e"].tolist(), "transitions": data["tr"].tolist(),
               "lengths": data["lengths"].tolist()}
    blob = json.dumps(payload).encode()
    td = tempfile.mkdtemp()
    pf = os.path.join(td, "payload.json")
    with open(pf, "wb") as fh:
        fh.write(blob)
    with open(pf, "rb") as fh:
        stdin_bytes = fh.read()

    ref_proc, _ = process_ms([sys.executable, "B03.py", "1", "17"], max(repeats, 5))
    sol_proc, sol_proc_min = process_ms([sys.executable, "solution.py"],
                                        max(repeats, 7), stdin_bytes=stdin_bytes)
    proc_budget = ref_proc / 6.0
    report("end-to-end process speed (stdin JSON payload)",
           sol_proc <= proc_budget,
           f"reference process {ref_proc:.1f} ms, solution process "
           f"{sol_proc:.1f} ms (min {sol_proc_min:.1f} ms), budget "
           f"{proc_budget:.1f} ms -> {ref_proc / sol_proc:.1f}x (need >= 6x)")

    # --- the CLI output must be the right answer, not just fast
    out = subprocess.run([sys.executable, "solution.py"], input=stdin_bytes,
                         capture_output=True, check=True).stdout
    got = json.loads(out)
    report("end-to-end process output correct", got == expected,
           f"n={len(got)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=7,
                    help="timing repeats (more repeats = steadier medians)")
    ap.add_argument("--quick", action="store_true",
                    help="skip the slower 500-frame and repeat-heavy checks")
    args = ap.parse_args()

    check_fixtures()
    check_independent_reference()
    check_edge_cases()
    check_random_diff(30 if args.quick else 60)
    check_performance(args.repeats)

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): {', '.join(FAILURES)}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
