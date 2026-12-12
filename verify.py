"""Local verification entry point for the pairwise-difference median task.

Run from the project root::

    /usr/local/bin/python3 verify.py

Every check prints one JSON line with the observed values; a final summary
line reports ``passed``/``failed``.  The process exits non-zero if any check
fails.  The public reference material ``S05.py`` is left untouched and is used
here as one of the independent oracles (the others are exact brute force with
:class:`fractions.Fraction` and hand-computed cases).
"""

from __future__ import annotations

import hashlib
import json
import random
import subprocess
import sys
import tracemalloc
from fractions import Fraction
from pathlib import Path
from statistics import median as _median
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from median_diff import median_pairwise_difference as solve  # noqa: E402

PYTHON = sys.executable or "/usr/local/bin/python3"
TOL = 1e-10          # absolute error budget from the task statement
MEM_BUDGET = 1 << 20  # 1 MiB temporary-allocation budget

RESULTS = []


def check(name, ok, **observed):
    RESULTS.append({"check": name, "ok": bool(ok), "observed": observed})
    print(json.dumps(RESULTS[-1], ensure_ascii=False, allow_nan=False), flush=True)
    return ok


# ---------------------------------------------------------------------------
# fixtures (identical to S05.fixture)
# ---------------------------------------------------------------------------

def fixture(seed, tier):
    rng = np.random.default_rng(seed)
    n = 17 if not tier else 1900
    a = rng.integers(-70, 70, n, dtype=np.int64) * 90 + (2 ** 53 if tier else 0)
    b = rng.integers(-100, 100, n // 2 + 8, dtype=np.int64) * 80 + (2 ** 53 if tier else 0)
    return a, b


def s05_value(tier, seed):
    """Run the published reference in a subprocess and return its median."""
    out = subprocess.run(
        [PYTHON, str(ROOT / "S05.py"), str(tier), str(seed), "--all"],
        capture_output=True, text=True, check=True, cwd=ROOT,
    )
    return json.loads(out.stdout)["values"][0]


# ---------------------------------------------------------------------------
# exact brute-force oracle
# ---------------------------------------------------------------------------

def brute_median(a, b):
    diffs = sorted(Fraction(x) - Fraction(y) for x in a for y in b)
    n = len(diffs)
    if n % 2:
        return diffs[n // 2]
    return (diffs[n // 2 - 1] + diffs[n // 2]) / 2


# ---------------------------------------------------------------------------
# 1. parity with the published reference on its own fixtures
# ---------------------------------------------------------------------------

def check_reference_parity():
    for tier in (0, 1, 2):
        for seed in (17, 2026):
            a, b = fixture(seed, tier)
            got = solve(a, b, output="fraction")
            ref = s05_value(tier, seed)
            err = abs(float(got) - float(ref))
            check(f"reference_parity_tier{tier}_seed{seed}",
                  err <= TOL and len(a) * len(b) == (17 * 16 if tier == 0 else 1900 * 958),
                  n=int(len(a)), m=int(len(b)), got=str(got), reference=ref,
                  abs_error=err)

    # the acceptance shape (1900 x 958) over many fresh fixtures, vectorised
    # in the reference's native int64 (exact: |values| stay below 2**63)
    worst = 0.0
    for seed in range(30):
        a, b = fixture(seed, 1)
        got = float(solve(a, b))
        ref = float(np.median((a[:, None] - b).ravel()))
        worst = max(worst, abs(got - ref))
    check("reference_parity_30_seeds_1900x958", worst <= TOL,
          fixtures=30, n=1900, m=958, max_abs_error=worst)


# ---------------------------------------------------------------------------
# 2. exactness against brute force over mixed numeric types
# ---------------------------------------------------------------------------

def check_bruteforce():
    rng = random.Random(7)
    worst = 0.0
    cases = 0
    for _ in range(250):
        n = rng.randint(1, 7)
        m = rng.randint(1, 7)
        base = rng.choice([0, 2 ** 53, -2 ** 53, 2 ** 60, 2 ** 53 + 1])
        kind = rng.choice(["int", "float", "mixed", "decimal", "fraction"])
        a = [base + rng.randint(-40, 40) for _ in range(n)]
        b = [base + rng.randint(-40, 40) for _ in range(m)]
        if kind == "float":
            a = [x + rng.choice([0.0, 0.5, 0.25, -0.125, 1e-3]) for x in a]
            b = [x + rng.choice([0.0, 0.5, 0.25, -0.125, 1e-3]) for x in b]
        elif kind == "mixed":
            a = [x if i % 2 else Fraction(x, 3) for i, x in enumerate(a)]
            b = [Fraction(y, 7) if i % 3 else y for i, y in enumerate(b)]
        elif kind == "decimal":
            from decimal import Decimal
            a = [Decimal(x) for x in a]
            b = [Decimal(y) / 10 for y in b]
        elif kind == "fraction":
            a = [Fraction(x, 2) for x in a]
            b = [Fraction(y, 5) for y in b]

        got = solve(a, b, output="fraction")
        ref = brute_median(a, b)
        if got != ref:
            check("bruteforce_exact", False, kind=kind, a=a, b=b,
                  got=str(got), expected=str(ref))
            return
        err = abs(float(got) - float(ref))
        worst = max(worst, err)
        cases += 1
    check("bruteforce_exact", worst <= TOL, cases=cases, max_abs_error=worst)


# ---------------------------------------------------------------------------
# 3. readings above 2**53: a float64 route provably loses the answer
# ---------------------------------------------------------------------------

def check_above_2_53():
    # Single pair straddling the float64 spacing boundary: the exact answer is
    # 1, but both readings collapse to the same float64, so the naive route
    # reports 0.
    base = 2 ** 53
    a = [base + 1]
    b = [base]
    expected = brute_median(a, b)          # exact, from Python ints
    got = solve(a, b, output="fraction")
    f64 = float(np.median((np.asarray(a, dtype=np.float64)[:, None]
                           - np.asarray(b, dtype=np.float64)).ravel()))
    check("above_2_53_exact",
          got == expected and abs(float(got) - float(expected)) <= TOL,
          got=str(got), expected=str(expected),
          float64_route=f64, float64_loses_answer=(f64 != float(expected)))

    a2 = [base + 1, base + 3, base + 5]
    b2 = [base, base + 2]
    expected2 = brute_median(a2, b2)
    got2 = solve(a2, b2, output="fraction")
    check("above_2_53_multi_point",
          got2 == expected2, got=str(got2), expected=str(expected2))

    big = [2 ** 60 + 7 * i for i in range(6)]
    big2 = [2 ** 60 - 5 * i for i in range(4)]
    expected3 = brute_median(big, big2)
    got3 = solve(big, big2, output="fraction")
    check("above_2_53_large_span",
          got3 == expected3, got=str(got3), expected=str(expected3))


# ---------------------------------------------------------------------------
# 4. multiplicity and even/odd median semantics
# ---------------------------------------------------------------------------

def check_multiplicity_and_parity():
    # repeated readings count once per occurrence: {5-1 four times} -> 4
    got = solve([5, 5], [1, 1], output="fraction")
    check("multiplicity_repeats", got == 4, got=str(got), expected="4")

    # a duplicate genuinely moves the median; deduplicating would give 5 here
    got = solve([0, 0, 0, 10], [0], output="fraction")   # [0,0,0,10] -> 0
    check("multiplicity_not_deduplicated", got == 0,
          got=str(got), expected="0", dedup_would_give=5)

    # odd number of differences -> single middle value
    got = solve([0], [0, 1, 2], output="fraction")   # {-2,-1,0} -> -1
    check("odd_count_single_middle", got == -1, got=str(got), expected="-1")

    # even number -> mean of the two middle values
    got = solve([0], [0, 2], output="fraction")      # {-2,0} -> -1
    check("even_count_mean", got == -1, got=str(got), expected="-1")

    # even count whose mean is a genuine half-integer
    got = solve([3], [0, 1, 2, 5], output="fraction")  # {-2,1,2,3} -> 3/2
    check("half_integer_median", got == Fraction(3, 2),
          got=str(float(got)), expected="3/2", exact=str(got))

    # all differences equal
    got = solve([3, 3], [1, 1, 1], output="fraction")  # nine 2s -> 2
    check("all_differences_equal", got == 2, got=str(got), expected="2")

    # even count whose two middle values straddle zero asymmetrically
    got = solve([0, 0], [5], output="fraction")       # [-5,-5] -> -5
    check("repeated_inputs_shift_median", got == -5, got=str(got), expected="-5")

    # single reading each
    got = solve([1], [2], output="fraction")
    check("single_pair", got == -1, got=str(got), expected="-1")


# ---------------------------------------------------------------------------
# 5. CLI parity (solve.py vs S05.py)
# ---------------------------------------------------------------------------

def check_cli():
    out = subprocess.run(
        [PYTHON, str(ROOT / "solve.py"), "1", "17", "--repeats", "3"],
        capture_output=True, text=True, check=True, cwd=ROOT,
    )
    payload = json.loads(out.stdout)
    ref = s05_value(1, 17)
    val = payload["values"][0]
    check("cli_parity_tier1",
          payload["n"] == 1900 and payload["m"] == 958
          and abs(float(val) - float(ref)) <= TOL,
          n=payload["n"], m=payload["m"], value=val,
          exact=payload["exact"], reference=ref, solver_ms=payload["solver_ms"])


# ---------------------------------------------------------------------------
# 6. temporary allocation budget
# ---------------------------------------------------------------------------

def measure_peak(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    try:
        fn()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak


def check_memory():
    a, b = fixture(17, 1)                     # allocated before tracing starts
    peak = measure_peak(lambda: solve(a, b))
    matrix_bytes = len(a) * len(b) * 8        # what the reference materialises
    check("temporary_allocation_budget",
          peak <= MEM_BUDGET,
          peak_bytes=int(peak), budget_bytes=MEM_BUDGET,
          reference_matrix_bytes=int(matrix_bytes),
          avoids_matrix=peak * 20 < matrix_bytes)

    # contrast: the reference's own strategy, measured in a subprocess
    script = (
        "import tracemalloc, numpy as np\n"
        "rng = np.random.default_rng(17)\n"
        "a = rng.integers(-70,70,1900,dtype=np.int64)*90 + 2**53\n"
        "b = rng.integers(-100,100,958,dtype=np.int64)*80 + 2**53\n"
        "tracemalloc.start(); tracemalloc.reset_peak()\n"
        "d = (a[:,None]-b).ravel(); np.median(d)\n"
        "print(tracemalloc.get_traced_memory()[1])\n"
    )
    proc = subprocess.run([PYTHON, "-c", script], capture_output=True, text=True)
    ref_peak = int(proc.stdout.strip() or 0)
    check("reference_matrix_exceeds_budget",
          ref_peak > MEM_BUDGET, reference_peak_bytes=ref_peak,
          budget_bytes=MEM_BUDGET, note="n*m matrix of the naive reference")


# ---------------------------------------------------------------------------
# 7. runtime
# ---------------------------------------------------------------------------

def check_runtime():
    a, b = fixture(17, 1)
    times = []
    for _ in range(5):
        start = perf_counter()
        solve(a, b)
        times.append((perf_counter() - start) * 1e3)
    got_ms = _median(times)
    ref_ms = float(json.loads(subprocess.run(
        [PYTHON, str(ROOT / "S05.py"), "1", "17", "--repeats", "3"],
        capture_output=True, text=True, check=True, cwd=ROOT).stdout)["reference_ms"])
    check("runtime_1900x958", got_ms <= max(50.0, 5 * ref_ms),
          solver_ms=got_ms, reference_ms=ref_ms,
          ratio=got_ms / ref_ms, runs_ms=times)


# ---------------------------------------------------------------------------
# 8. input validation
# ---------------------------------------------------------------------------

def check_validation():
    ok = True
    cases = []
    for label, args in [
        ("empty_first", ([], [1, 2])),
        ("empty_second", ([1, 2], [])),
        ("nan", ([float("nan")], [1])),
        ("inf", ([1], [float("inf")])),
        ("not_a_number", (["x"], [1])),
    ]:
        try:
            solve(*args)
        except (ValueError, TypeError):
            cases.append((label, "raised"))
        else:
            cases.append((label, "accepted"))
            ok = False
    check("input_validation", ok, cases=cases)


# ---------------------------------------------------------------------------
# 9. public reference material preserved
# ---------------------------------------------------------------------------

def check_s05_preserved():
    on_disk = (ROOT / "S05.py").read_bytes()
    digest = hashlib.sha256(on_disk).hexdigest()
    try:
        blob = subprocess.run(
            ["git", "cat-file", "-p", "HEAD:S05.py"],
            capture_output=True, check=True, cwd=ROOT,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        # not a git checkout: fall back to the fact that the file still
        # parses and still exposes its reference fixture/summarize helpers
        check("S05_unchanged", _s05_still_usable(), sha256=digest,
              note="git unavailable; checked importability instead")
        return
    check("S05_unchanged",
          hashlib.sha256(blob).hexdigest() == digest, sha256=digest)


def _s05_still_usable():
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("S05_ref", ROOT / "S05.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return callable(module.fixture) and callable(module.summarize)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    RESULTS.clear()
    check_reference_parity()
    check_bruteforce()
    check_above_2_53()
    check_multiplicity_and_parity()
    check_cli()
    check_memory()
    check_runtime()
    check_validation()
    check_s05_preserved()

    failed = [r for r in RESULTS if not r["ok"]]
    print(json.dumps({"summary": {"passed": len(RESULTS) - len(failed),
                                  "failed": len(failed),
                                  "total": len(RESULTS)}}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
