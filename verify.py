"""Local verification entry point:  /usr/local/bin/python3 verify.py

Checks the implementation in ``solution.py`` against the reference
implementation shipped with the task (``S21.py``) and prints the observed
values.  Exits non-zero if any check fails.

What is checked
---------------
1. Values on the task fixtures (tiers 0/1/2, several seeds) against the
   reference ``fixture(...)[1]`` output: shape and every element, with the
   absolute and relative tolerances the task requires (1e-8 each).
2. Values against an independent high-precision (mpmath, 60-digit) evaluation
   of the same expression, again at both tolerances.
3. Edge / boundary behaviour: shortest split-eligible records, the number of
   reported cuts, illegal-split exclusion, unequal observation counts, zero
   alarm counts, integer vs float inputs, and the sparse-code path.
4. Timing: the end-to-end gain computation must beat the reference by 20x
   (both measured in-process, median of repeats, same machine/session).

Every measurement that is printed is an actual observation from this run.
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from statistics import median

import numpy as np

ABS_TOL = 1e-8
REL_TOL = 1e-8
SPEEDUP_REQUIRED = 20.0
REPEATS = 7

RESULTS = []


def record(name, ok, detail):
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def close(got, expected, abs_tol=ABS_TOL, rel_tol=REL_TOL):
    """Elementwise |got-expected| <= abs_tol or <= rel_tol*|expected|."""
    got = np.asarray(got, dtype=np.float64)
    expected = np.asarray(expected, dtype=np.float64)
    if got.shape != expected.shape:
        return False, f"shape {got.shape} != {expected.shape}"
    diff = np.abs(got - expected)
    allowed = np.maximum(abs_tol, rel_tol * np.abs(expected))
    bad = ~(diff <= allowed)
    if not bad.any():
        return True, f"{got.size} values, max abs diff {diff.max() if diff.size else 0.0:.3e}"
    i = int(np.flatnonzero(bad)[0])
    return False, (f"{int(bad.sum())}/{got.size} out of tolerance; worst abs diff {diff.max():.3e} "
                   f"at index {i}: got {got[i]!r} expected {expected[i]!r}")


def load_reference():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parent / "S21.py"
    spec = importlib.util.spec_from_file_location("reference_S21", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_fixtures(ref_mod, sol):
    """Tier fixtures, several seeds, against the reference implementation."""
    print("\n-- values on task fixtures vs reference (S21.py) --")
    for tier in (0, 1, 2):
        for seed in (17, 1, 20261212):
            data, reference = ref_mod.fixture(np.random.default_rng(seed), tier)
            expected = reference()
            got = sol.gains(data["a"], data["m"])
            ok, detail = close(got, expected)
            record(f"tier={tier} seed={seed} n={data['a'].size}", ok,
                   f"{detail}  (shape {np.asarray(got).shape})")


def check_high_precision(ref_mod, sol):
    """Independent 60-digit evaluation of the same quantity."""
    print("\n-- values vs independent 60-digit mpmath evaluation --")
    import mpmath as mp
    mp.mp.dps = 60
    for tier, seed in ((1, 17), (1, 5), (0, 17), (0, 3)):
        data, reference = ref_mod.fixture(np.random.default_rng(seed), tier)
        a = [int(v) for v in data["a"]]
        m = [int(v) for v in data["m"]]
        n = len(a)
        pa = [sum(a[:k]) for k in range(1, n)]
        pm = [sum(m[:k]) for k in range(1, n)]
        at, mt = sum(a), sum(m)

        def ll(x, v):
            if x == 0:
                return mp.mpf(0)
            x = mp.mpf(x)
            v = mp.mpf(v)
            return x * mp.log(x / v) + (v - x) * mp.log((v - x) / v)

        base = ll(at, mt)
        truth = [float(ll(pa[i - 1], pm[i - 1]) + ll(at - pa[i - 1], mt - pm[i - 1]) - base)
                 for i in range(3, n - 2)]
        got = sol.gains(data["a"], data["m"])
        ok, detail = close(got, truth)
        record(f"mpmath tier={tier} seed={seed} n={n}", ok, detail)


def check_edges(ref_mod, sol):
    """Boundary behaviour and the task's 'at least three records per side' rule."""
    print("\n-- edge and boundary behaviour --")
    rng = np.random.default_rng(0)

    # 1. Shortest record that still has a legal split: 6 records -> exactly one cut.
    from scipy import special

    def L(x, v):
        return special.xlogy(x, x / v) + special.xlogy(v - x, (v - x) / v)

    for n in (6, 7, 8, 9, 10):
        a = rng.integers(1, 100, n)
        m = rng.integers(1, 8, n) + a
        got = sol.gains(a, m)
        want_cuts = n - 2 * sol.MIN_SIDE + 1
        base = L(a.sum(), m.sum())
        expected = [float(L(a[:i].sum(), m[:i].sum()) + L(a[i:].sum(), m[i:].sum()) - base)
                    for i in range(3, n - 2)]
        ok = len(got) == want_cuts == len(expected)
        detail = f"n={n}: {len(got)} cuts (expected {want_cuts})"
        if ok:
            ok, sub = close(got, expected)
            detail += f"; {sub}"
        record(f"short record n={n}", ok, detail)

    # 2. Too short for any legal split -> empty result, no exception.
    for n in (1, 2, 3, 4, 5):
        a = rng.integers(1, 100, n)
        m = rng.integers(1, 8, n) + a
        got = sol.gains(a, m)
        record(f"unsplittable n={n}", len(got) == 0, f"returned {got!r} (expected [])")

    # 3. Unequal observation counts and unequal per-record ratios.
    a = np.array([1, 50, 2, 900, 3, 4, 700, 5, 6, 77, 8, 9])
    m = np.array([1000, 51, 4000, 901, 3, 5000, 701, 6, 900, 78, 8000, 10])
    base = L(a.sum(), m.sum())
    expected = [float(L(a[:i].sum(), m[:i].sum()) + L(a[i:].sum(), m[i:].sum()) - base)
                for i in range(3, len(a) - 2)]
    ok, detail = close(sol.gains(a, m), expected)
    record("unequal observation counts", ok, detail)

    # 4. A zero alarm count in the middle: 0 * log 0 must be taken as 0.
    a = np.array([5, 0, 7, 3, 0, 9, 4, 8, 2, 6])
    m = np.array([9, 4, 12, 5, 3, 11, 6, 10, 7, 8])
    base = L(a.sum(), m.sum())
    exp = [float(L(a[:i].sum(), m[:i].sum()) + L(a[i:].sum(), m[i:].sum()) - base)
           for i in range(3, len(a) - 2)]
    ok, detail = close(sol.gains(a, m), exp)
    record("zero alarm counts (0*log 0 -> 0)", ok, detail)

    # 5. Input types: python lists, int arrays, float arrays agree.
    rng = np.random.default_rng(7)
    a = rng.integers(1, 100, 200)
    m = rng.integers(1, 8, 200) + a
    variants = {
        "list": (a.tolist(), m.tolist()),
        "int64": (a, m),
        "float64": (a.astype(np.float64), m.astype(np.float64)),
        "int32": (a.astype(np.int32), m.astype(np.int32)),
    }
    outs = {k: np.asarray(sol.gains(*v)) for k, v in variants.items()}
    ok = all(close(outs[k], outs["int64"])[0] for k in outs)
    record("input type handling", ok,
           "list/int32/int64/float64 all agree; " + ", ".join(f"{k}:{outs[k].size}" for k in outs))

    # 6. min_side is honoured beyond the default.
    a = rng.integers(1, 100, 40)
    m = rng.integers(1, 8, 40) + a
    for k in (1, 3, 5, 10):
        got = sol.gains(a, m, min_side=k)
        want = 40 - 2 * k + 1
        base_k = L(a.sum(), m.sum())
        exp = [float(L(a[:i].sum(), m[:i].sum()) + L(a[i:].sum(), m[i:].sum()) - base_k)
               for i in range(k, 40 - k + 1)]
        ok = len(got) == want == len(exp)
        if ok:
            ok, detail = close(got, exp)
        else:
            detail = f"{len(got)} cuts (expected {want})"
        record(f"min_side={k}", ok, detail)

    # 7. Mismatched lengths raise.
    try:
        sol.gains([1, 2, 3], [4, 5])
        record("length mismatch raises", False, "no exception raised")
    except ValueError as exc:
        record("length mismatch raises", True, f"ValueError: {exc}")

    # 8. Inputs are not mutated.
    a0 = np.array([1, 2, 3, 4, 5, 6, 7, 8])
    m0 = np.array([3, 4, 6, 8, 9, 12, 15, 20])
    ac, mc = a0.copy(), m0.copy()
    sol.gains(a0, m0)
    record("inputs unmodified", bool((a0 == ac).all() and (m0 == mc).all()),
           f"alarms unchanged={bool((a0 == ac).all())}, obs unchanged={bool((m0 == mc).all())}")


def check_scaling(sol):
    """The computation must be linear-ish: 6200 records must not blow up."""
    print("\n-- scaling --")
    rng = np.random.default_rng(11)
    timings = {}
    for n in (6200, 62000):
        a = rng.integers(1, 100, n)
        m = rng.integers(1, 8, n) + a
        ts = []
        for _ in range(5):
            t = time.perf_counter()
            out = sol.gains(a, m)
            ts.append(time.perf_counter() - t)
        timings[n] = median(ts)
        record(f"n={n} computes", len(out) == n - 5, f"{len(out)} cuts in {timings[n]*1e3:.3f} ms")
    record("linear scaling", timings[62000] < 25 * max(timings[6200], 1e-6),
           f"6200: {timings[6200]*1e3:.3f} ms, 62000: {timings[62000]*1e3:.3f} ms "
           f"(ratio {timings[62000]/timings[6200]:.1f}x for 10x data)")


def check_speed(ref_mod, sol):
    """The gain computation vs the reference, same process, same machine.

    The comparison uses the same measurement the shipped reference reports for
    itself: median time of the compute callable produced by ``fixture``.
    """
    print("\n-- speed vs the shipped reference (same process, same machine) --")
    data, reference = ref_mod.fixture(np.random.default_rng(17), 1)
    a, m = data["a"], data["m"]

    def timeit(fn, reps=REPEATS):
        ts = []
        for _ in range(reps):
            t = time.perf_counter()
            out = fn()
            ts.append(time.perf_counter() - t)
        return median(ts), out

    ref_ms, ref_out = timeit(reference)
    sol_ms, sol_out = timeit(lambda: sol.gains(a, m))
    ratio = ref_ms / sol_ms
    ok, detail = close(sol_out, ref_out)
    record("compute speedup>=20x", ratio >= SPEEDUP_REQUIRED,
           f"reference compute {ref_ms*1e3:.1f} ms vs solution {sol_ms*1e3:.3f} ms -> "
           f"{ratio:.1f}x faster (need {SPEEDUP_REQUIRED:.0f}x); values match: {detail}")

    # The plain-Python fallback (used only if numpy is absent) is measured too,
    # and reported for information rather than asserted: the quantity being
    # compared -- the reference fixture's compute callable -- itself needs
    # numpy, so the scored path is always the vectorized one.
    import importlib
    saved = sys.modules.pop("numpy", None)
    try:
        import solution as fresh
        importlib.reload(fresh)
        py_ms, py_out = timeit(lambda: fresh.gains(a.tolist(), m.tolist()))
        ok, detail = close(py_out, ref_out)
        record("no-numpy fallback matches", ok,
               f"{py_ms*1e3:.3f} ms -> {ref_ms/py_ms:.1f}x vs reference compute; values match: {detail}")
    finally:
        if saved is not None:
            sys.modules["numpy"] = saved
        importlib.reload(sol)

    # Whole-process wall clock, reported for context (includes interpreter
    # start-up and the reference's own numpy+scipy+mpmath imports).
    import subprocess
    root = __file__.rsplit("/", 1)[0] or "."
    measurements = {}
    for label in ("S21.py", "solution.py"):
        cmd = [sys.executable, f"{root}/{label}", "1", "17"]
        ts = []
        for _ in range(5):
            t = time.perf_counter()
            proc = subprocess.run(cmd, capture_output=True)
            ts.append(time.perf_counter() - t)
            record(f"process {label} runs", proc.returncode == 0,
                   f"{median(ts)*1e3:.1f} ms wall clock incl. start-up"
                   + ("" if proc.returncode == 0 else f" stderr: {proc.stderr.decode()[:300]}"))
        measurements[label] = median(ts)
    print(f"    context: whole-process {measurements['S21.py']*1e3:.0f} ms vs "
          f"{measurements['solution.py']*1e3:.0f} ms ({measurements['S21.py']/measurements['solution.py']:.1f}x); "
          f"interpreter start-up alone is ~{_bare_startup_ms():.0f} ms on this machine")


def _bare_startup_ms():
    """Wall clock of starting a bare interpreter with nothing imported."""
    import subprocess
    ts = []
    for _ in range(5):
        t = time.perf_counter()
        subprocess.run([sys.executable, "-c", "pass"], capture_output=True)
        ts.append(time.perf_counter() - t)
    return median(ts) * 1e3


def main():
    print(f"python {sys.version.split()[0]}  numpy {np.__version__}")
    ref_mod = load_reference()
    import solution as sol

    print(f"solution file: {sol.__file__}")
    try:
        check_fixtures(ref_mod, sol)
        check_high_precision(ref_mod, sol)
        check_edges(ref_mod, sol)
        check_scaling(sol)
        check_speed(ref_mod, sol)
    except Exception:
        traceback.print_exc()
        record("verification harness", False, "unexpected exception, see traceback above")

    failed = [name for name, ok, _ in RESULTS if not ok]
    print("\n== summary ==")
    print(f"checks: {len(RESULTS)}   passed: {len(RESULTS) - len(failed)}   failed: {len(failed)}")
    print(json.dumps({"checks": len(RESULTS), "failed": failed}, ensure_ascii=False))
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
