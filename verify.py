"""Local verification entry point.

Run with::

    /usr/local/bin/python3 verify.py

It exercises the project implementation (``quantile.py``) against the
high-precision benchmark shipped with the task (``S03.py``), reports the
observed values, and exits non-zero if any requirement is violated:

* 120 distinct thresholds -> 120 finite quantiles;
* the mapping is monotone in the threshold;
* relative error versus the high-precision reference <= 2e-10;
* whole-batch wall time <= 1/20 of the reference benchmark on this machine,
  including batches that mix the most extreme threshold with ordinary ones.
"""

import json
import sys
import time
import traceback
from statistics import median

import numpy as np
import mpmath as mp

from quantile import quantiles

REL_TOL = 2e-10
SPEEDUP_FACTOR = 20

FAILURES = []
NOTES = {}


def observe(name, value):
    NOTES[name] = value
    print(f"observed {name} = {json.dumps(value, allow_nan=False)}")


def check(condition, name, detail=""):
    if condition:
        print(f"PASS {name}" + (f"  ({detail})" if detail else ""))
    else:
        print(f"FAIL {name}" + (f"  ({detail})" if detail else ""))
        FAILURES.append(name)


def high_precision_quantile(y, dps=64, max_steps=60):
    """Invert log Phi(z) = y at high precision; independent of quantile.py.

    Uses mpmath's arbitrary-range arithmetic, where Phi(z) never underflows
    no matter how small it is.  ``Phi`` is evaluated through the lower tail
    only (``Phi(z) = 1 - Phi(-z)`` when ``z > 0``), so no digit is lost when
    the result is close to 1.  Two evaluations of ``Phi`` feed a balanced
    Illinois-style regula falsi, whose bracket cannot escape: every loop is
    hard-capped, so this helper always terminates.
    """
    from scipy import special

    with mp.workdps(dps):
        ya = mp.mpf(y)
        sqrt2 = mp.sqrt(2)

        def log_Phi(u):
            if u >= 0:
                return mp.log1p(-mp.erfc(u / sqrt2) / 2)
            return mp.log(mp.erfc(-u / sqrt2) / 2)

        def f(u):  # logPhi - y, strictly increasing in u
            return log_Phi(u) - ya

        # Seed: ndtri_exp overflows for |y| below ~1e-308, so fall back to
        # the mirrored upper tail, log(1 - Phi(z)) = log(-expm1(y)).
        if abs(ya) > mp.mpf("1e-8"):
            seed = float(special.ndtri_exp(y))
        else:
            seed = -float(special.ndtri_exp(
                float(mp.log(-mp.expm1(ya)))))
        z = mp.mpf(seed) if seed == seed and abs(seed) != float("inf") \
            else mp.mpf("8")

        # Bracket first: monotone f, so f(lo) < 0 < f(hi) suffices.
        step = max(mp.mpf(1), mp.sqrt(2 * max(-ya, mp.mpf("1e-300"))) * mp.mpf("0.25"))
        lo, hi = z - step, z + step
        for _ in range(max_steps):
            if f(lo) < 0 and f(hi) > 0:
                break
            if f(lo) >= 0:
                lo -= step
                step *= 2
            elif f(hi) <= 0:
                hi += step
                step *= 2
        else:
            raise RuntimeError(f"could not bracket y={y!r}")

        # Regula falsi (Illinois) on [lo, hi]; conversion is superlinear and
        # each step is local, so 200 steps reach full working precision.
        flo, fhi = f(lo), f(hi)
        side = 0
        for _ in range(200):
            mid = (lo * fhi - hi * flo) / (fhi - flo)
            if mid == lo or mid == hi:
                mid = (lo + hi) / 2
            fm = f(mid)
            if fm == 0:
                return float(mid)
            if fm > 0:
                hi, fhi = mid, fm
                if side == 1:
                    flo /= 2
                side = 1
            else:
                lo, flo = mid, fm
                if side == -1:
                    fhi /= 2
                side = -1
            if hi - lo <= abs(mid) * mp.mpf("1e-60"):
                break
        return float((lo + hi) / 2)


def timed_solve(logp, repeats=9):
    samples = []
    result = None
    for _ in range(repeats):
        start = time.perf_counter_ns()
        result = quantiles(logp)
        samples.append((time.perf_counter_ns() - start) / 1e6)
    return result, median(samples)


def assert_monotone(y, z, label):
    order = np.argsort(y)
    ys, zs = y[order], z[order]
    diff = np.diff(zs)
    nondecreasing = bool(np.all(diff >= 0))
    strict_where_distinct = bool(np.all(diff[ys[1:] != ys[:-1]] > 0))
    check(nondecreasing and strict_where_distinct, f"monotone/{label}",
          f"steps={zs.size}")
    return nondecreasing and strict_where_distinct


def section_reference_fixtures():
    import S03

    print("\n== reference benchmark fixtures (S03.py) ==")
    worst_rel = 0.0
    for tier in (0, 1, 2):
        for seed in (17, 3, 2024):
            data, reference = S03.fixture(np.random.default_rng(seed), tier)
            y = np.asarray(data["logp"], dtype=np.float64)
            expected = np.asarray(reference(), dtype=np.float64)
            got, elapsed = timed_solve(y)
            rel = np.abs(got - expected) / np.abs(expected)
            worst_rel = max(worst_rel, float(rel.max()))
            distinct = len(np.unique(y))
            check(got.shape == expected.shape, f"shape/tier{tier}/seed{seed}",
                  f"{got.shape}")
            check(bool(np.all(np.isfinite(got))), f"finite/tier{tier}/seed{seed}",
                  f"max|z|={float(np.abs(got).max()):.6g}")
            check(float(rel.max()) <= REL_TOL, f"rel-error/tier{tier}/seed{seed}",
                  f"max={float(rel.max()):.3e} n={y.size} distinct={distinct}")
            assert_monotone(y, got, f"tier{tier}/seed{seed}")
            print(f"  tier={tier} seed={seed} n={y.size} distinct={distinct} "
                  f"logp_range=[{y.min():.3f}, {y.max():.3f}] "
                  f"max_rel={float(rel.max()):.3e} solved_ms={elapsed:.3f}")
    observe("worst_relative_error_vs_reference", float(worst_rel))


def section_extreme_mix():
    """120 distinct thresholds mixing far tail with ordinary values."""
    print("\n== 120 distinct thresholds, extreme mixed with ordinary ==")
    rng = np.random.default_rng(4242)
    y = -np.exp(rng.uniform(np.log(1.0), np.log(9100.0), 120))
    got, elapsed = timed_solve(y)
    check(bool(np.all(np.isfinite(got))), "mixed/finite",
          f"max|z|={float(np.abs(got).max()):.6g}")
    check(len(np.unique(y)) == 120, "mixed/120-distinct-thresholds",
          f"{len(np.unique(y))}")
    assert_monotone(y, got, "mixed")
    # Back-consistency: log Phi(z) must reproduce the threshold.  With
    # dlogPhi/dz = phi/Phi ~ |z| this bounds the relative error in z by
    # roughly half the relative residual in y.
    from scipy import special
    back = special.log_ndtr(got)
    residual = np.abs(back - y) / np.abs(y)
    check(float(residual.max()) <= 1e-11, "mixed/back-consistency",
          f"max relative residual in log Phi={float(residual.max()):.3e}")
    # Cross-check a sample (including the two extremes and an ordinary one)
    # against an independent 60-digit inversion.
    idx = [int(np.argmin(y)), int(np.argmax(y)), len(y) // 2]
    for i in idx:
        reference = high_precision_quantile(float(y[i]))
        rel = abs(float(got[i]) - reference) / max(abs(reference), 1.0)
        check(rel <= REL_TOL, f"mixed/independent-ref[{i}]",
              f"y={y[i]:.6f} z={float(got[i]):.12g} ref={reference:.12g} rel={rel:.3e}")
    observe("mixed_solved_ms", round(elapsed, 4))

    # Thresholds differing only by an ULP must still map strictly upward.
    base = -801.0
    pair = np.array([base, np.nextafter(base, -np.inf),
                     np.nextafter(base, -np.inf) * 1.0000000000000002])
    vals = quantiles(pair)
    check(bool(np.all(np.isfinite(vals))), "ulps/finite")
    check(bool(np.all(np.diff(vals[np.argsort(pair)]) > 0)),
          "ulps/strictly-increasing",
          f"gap={np.diff(vals[np.argsort(pair)]).min():.3e}")

    # Duplicate thresholds are legal and must map to identical quantiles.
    dup = np.array([-20.0, -9100.0, -20.0, -9100.0, -7.0, -7.0])
    vals = quantiles(dup)
    check(bool(np.all(vals[dup == -20.0] == vals[dup == -20.0][0])
               and np.all(vals[dup == -9100.0] == vals[dup == -9100.0][0])
               and np.all(vals[dup == -7.0] == vals[dup == -7.0][0])),
          "duplicates/identical-images")
    assert_monotone(dup, vals, "duplicates")


def section_numeric_tail():
    print("\n== numeric range beyond the fixture ==")
    grid = np.array([-5e-324, -1e-308, -1e-300, -1e-30, -1e-12, -1e-6, -0.1,
                     -0.5, -0.6931, -1.0, -2.0, -5.0, -7.0, -7.5, -20.0,
                     -100.0, -799.5, -800.0, -800.5, -5000.0, -9079.0,
                     -9100.0, -20000.0, -1e5, -1e6, -1e10, -1e50, -1e300])
    vals = quantiles(grid)
    check(bool(np.all(np.isfinite(vals))), "tail/finite",
          f"max|z|={float(np.abs(vals).max()):.6g}")
    assert_monotone(grid, vals, "tail")
    from scipy import special
    # Relative residual in log Phi; thresholds at or below -1 in scale are
    # the ones the task can meaningfully demand relative accuracy for.  For
    # |y| << 1 the map is ill-conditioned near z = 0 (dlogPhi/dz -> 0.4),
    # and a threshold below 2^-53 carries no information about z's sign.
    scalable = grid <= -1.0
    residual = np.abs(special.log_ndtr(vals[scalable]) - grid[scalable]) \
        / np.abs(grid[scalable])
    check(float(residual.max()) <= 1e-11, "tail/back-consistency",
          f"max relative residual={float(residual.max()):.3e}")
    # Shallow thresholds only need absolute agreement: |z - z_ref| small.
    for y in (-5e-324, -1e-300, -1e-12, -0.1, -0.5):
        reference = high_precision_quantile(float(y))
        gap = abs(float(quantiles([y])[0]) - reference)
        check(gap <= 1e-15 * max(1.0, abs(reference)),
              f"tail/shallow-abs[{y:g}]", f"|z-z_ref|={gap:.3e}")
    for y in (-1e-6, -1.0, -7.0, -800.0, -9100.0, -20000.0, -1e6):
        reference = high_precision_quantile(float(y))
        rel = abs(float(quantiles([y])[0]) - reference) / abs(reference)
        check(rel <= REL_TOL, f"tail/independent-ref[{y:g}]",
              f"rel={rel:.3e}")
    samples = [-5e-324, -1e-300, -7.0, -800.0, -9100.0, -1e6, -1e300]
    print("  y -> z samples: " +
          ", ".join(f"{y:g}->{z:.10g}"
                    for y, z in zip(samples, quantiles(samples).tolist())))


def section_contract():
    print("\n== input contract ==")
    scalar = quantiles(-7.0)
    check(np.isfinite(float(scalar)), "contract/scalar",
          f"z={float(scalar):.12g}")
    shaped = quantiles(np.full((4, 5), -12.0))
    check(shaped.shape == (4, 5), "contract/shape", f"{shaped.shape}")
    empty = quantiles(np.array([], dtype=float))
    check(empty.size == 0, "contract/empty")
    mapping = quantiles({"logp": np.array([-9100.0, -7.0])})
    check(bool(np.all(np.isfinite(mapping))), "contract/mapping-input")
    for bad, label in [([np.nan], "nan"), ([-np.inf], "neg-inf"),
                       ([0.0], "zero"), ([0.3], "positive")]:
        try:
            quantiles(bad)
        except (ValueError, FloatingPointError):
            check(True, f"contract/rejects-{label}")
        else:
            check(False, f"contract/rejects-{label}", "no exception raised")


def section_speed():
    print("\n== performance: whole batch vs reference benchmark ==")
    import S03
    data, reference = S03.fixture(np.random.default_rng(17), 1)  # 120 mixed
    y = np.asarray(data["logp"], dtype=np.float64)
    ref_samples = []
    for _ in range(3):
        start = time.perf_counter_ns()
        expected = reference()
        ref_samples.append((time.perf_counter_ns() - start) / 1e6)
    ref_ms = median(ref_samples)
    got, mine_ms = timed_solve(y, repeats=11)
    rel = float(np.max(np.abs(got - np.asarray(expected)) / np.abs(expected)))
    budget_ms = ref_ms / SPEEDUP_FACTOR
    ratio = ref_ms / mine_ms if mine_ms else float("inf")
    check(rel <= REL_TOL, "speed/batch-correctness", f"max_rel={rel:.3e}")
    check(mine_ms <= budget_ms, "speed/batch-time",
          f"mine={mine_ms:.3f}ms budget={budget_ms:.3f}ms ratio={ratio:.0f}x")
    observe("reference_ms", round(ref_ms, 3))
    observe("implementation_ms", round(mine_ms, 3))
    observe("speedup_ratio", round(ratio, 1))
    observe("required_min_ratio", SPEEDUP_FACTOR)


def main():
    sections = [section_reference_fixtures, section_extreme_mix,
                section_numeric_tail, section_contract, section_speed]
    for section in sections:
        try:
            section()
        except Exception:
            failures_before = len(FAILURES)
            FAILURES.append(f"{section.__name__}: exception")
            print(f"FAIL {section.__name__} raised:")
            traceback.print_exc()
            if len(FAILURES) == failures_before:
                FAILURES.append(f"{section.__name__}: unknown exception")
    print("\nsummary " + json.dumps(
        {"failures": len(FAILURES), "failed_checks": FAILURES,
         "observations": NOTES}, ensure_ascii=False, allow_nan=False, default=str))
    if FAILURES:
        print("VERIFICATION FAILED")
        return 1
    print("VERIFICATION PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
