#!/usr/bin/env python3
"""Local verification entry point for the cyclic-quantization-table task.

Run with the prescribed interpreter:

    /usr/local/bin/python3 verify.py

What it does, using only the local workspace and local processes:
  1. Compiles the published reference N11.cpp (unchanged) as the baseline
     benchmark and the project's O(n) implementation (src/fast_bench.cpp
     + src/min_rotation.h), plus the C++ correctness/fuzz suite.
  2. Runs the full correctness suite: fixed boundary cases, exhaustive
     enumeration of all short strings over alphabets of size 2/3/4,
     200,000 randomized oracle comparisons, structured periodic cases
     and full 500x1300 generated tables.
  3. For every benchmark shape/seed, runs reference and fast binaries
     with the same CLI and "all" value output and compares count,
     fingerprint and EVERY offset item by item.
  4. Measures the same batch workload with the reference harness's own
     median methodology and enforces the task's runtime rule: the whole
     500x1300 batch must finish within 1/10 of the same-machine
     reference time (speedup >= 10x).

Prints all observed values and writes build/verify_report.json.
Exits non-zero if any check or the performance gate fails.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"

REF_SRC = ROOT / "N11.cpp"
FAST_SRC = ROOT / "src" / "fast_bench.cpp"
HEADER = ROOT / "src" / "min_rotation.h"
TEST_SRC = ROOT / "tests" / "test_min_rotation.cpp"

REF_BIN = BUILD / "ref_bench"
FAST_BIN = BUILD / "fast_bench"
TEST_BIN = BUILD / "test_min_rotation"

# Correctness matrix: (kind/shape, seed).  kind 0 = 10x25 smoke shape;
# kind 1 = 500x1300 with 2 sparse markers/row; kind 2 = 500x1300 with 6.
CORRECTNESS_MATRIX = [
    (0, 17), (0, 1),
    (1, 17), (1, 1), (1, 42), (1, 20261212),
    (2, 17), (2, 1), (2, 42), (2, 20261212),
]

# Performance gate matrix (the task's headline batch shape).
TIMING_MATRIX = [(1, 17), (2, 17), (1, 42), (2, 42)]
TIMING_REPEATS = 21   # odd -> printed median is the true middle run
TIMING_TRIALS = 3
SPEEDUP_REQUIRED = 10.0  # fast batch <= reference / 10


class VerifyError(Exception):
    pass


def log(msg: str = "") -> None:
    print(msg, flush=True)


def run_process(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def detect_cxx() -> str:
    cxx = os.environ.get("CXX")
    if cxx:
        return cxx
    for candidate in ("clang++", "g++", "c++"):
        found = shutil.which(candidate)
        if found:
            return found
    raise VerifyError("No C++ compiler found (set CXX or install clang++/g++).")


def compile_binary(cxx: str, sources: list[Path], out: Path,
                   extra: list[str] | None = None) -> None:
    BUILD.mkdir(exist_ok=True)
    cmd = [cxx, "-std=c++17", "-O2", "-DNDEBUG", "-Wall", "-Wextra"]
    if extra:
        cmd.extend(extra)
    cmd.extend(str(p) for p in sources)
    cmd.extend(["-o", str(out)])
    log("  $ " + " ".join(cmd))
    proc = run_process(cmd, timeout=300)
    if proc.returncode != 0:
        log(proc.stdout)
        log(proc.stderr)
        raise VerifyError(f"Compilation failed for {out.name} (rc={proc.returncode})")
    if proc.stderr.strip():
        log("  compiler diagnostics:\n" + proc.stderr.strip())


def parse_bench_output(text: str) -> tuple[list[str], list[int]]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise VerifyError("Benchmark produced no output")
    header = lines[0].split()
    values: list[int] = []
    if len(lines) >= 2:
        values = [int(tok) for tok in lines[1].split()]
    return header, values


def run_bench(binary: Path, kind: int, seed: int, repeats: int,
              all_values: bool = False):
    cmd = [str(binary), str(kind), str(seed), str(repeats)]
    if all_values:
        cmd.append("all")
    return run_process(cmd, timeout=300)


def section(title: str) -> None:
    log()
    log("=" * 72)
    log(title)
    log("=" * 72)


def main() -> int:
    report: dict = {
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cwd": str(ROOT),
        "checks": [],
        "timing": [],
        "passed": False,
    }
    failures: list[str] = []

    try:
        section("1. Environment")
        cxx = detect_cxx()
        try:
            cxx_version = run_process([cxx, "--version"], timeout=30).stdout.splitlines()[0]
        except Exception:
            cxx_version = cxx
        log(f"  python   : {sys.version.split()[0]} ({sys.executable})")
        log(f"  platform : {platform.platform()} / {platform.machine()}")
        log(f"  compiler : {cxx_version}")
        report["compiler"] = cxx_version

        if not REF_SRC.exists():
            raise VerifyError(f"Reference material missing: {REF_SRC}")
        if not FAST_SRC.exists() or not HEADER.exists() or not TEST_SRC.exists():
            raise VerifyError("Project sources missing (src/ or tests/).")

        section("2. Compile reference baseline, fast implementation and tests")
        compile_binary(cxx, [REF_SRC], REF_BIN)
        compile_binary(cxx, [FAST_SRC], FAST_BIN, extra=["-I", str(ROOT / "src")])
        compile_binary(cxx, [TEST_SRC], TEST_BIN)
        log("  All three binaries built.")

        section("3. Correctness suite (oracle + exhaustive + fuzz + boundary)")
        t0 = time.perf_counter()
        test_proc = run_process([str(TEST_BIN)], timeout=300)
        test_seconds = time.perf_counter() - t0
        log(test_proc.stdout.strip())
        if test_proc.stderr.strip():
            log("  test stderr:\n" + test_proc.stderr.strip()[:4000])
        report["test_suite_rc"] = test_proc.returncode
        report["test_suite_seconds"] = round(test_seconds, 3)
        if test_proc.returncode != 0 or "TEST_OK" not in test_proc.stdout:
            failures.append("C++ correctness suite failed")
        else:
            log(f"  Correctness suite passed in {test_seconds:.2f}s.")

        section("4. Item-by-item output agreement with N11.cpp reference")
        for kind, seed in CORRECTNESS_MATRIX:
            ref_proc = run_bench(REF_BIN, kind, seed, 3, all_values=True)
            fast_proc = run_bench(FAST_BIN, kind, seed, 3, all_values=True)
            if ref_proc.returncode != 0 or fast_proc.returncode != 0:
                failures.append(f"bench run failed kind={kind} seed={seed}: "
                                f"ref rc={ref_proc.returncode} fast rc={fast_proc.returncode}")
                log(f"  [FAIL] kind={kind} seed={seed} process error")
                continue
            ref_hdr, ref_vals = parse_bench_output(ref_proc.stdout)
            fast_hdr, fast_vals = parse_bench_output(fast_proc.stdout)
            count_ok = ref_hdr[0] == fast_hdr[0] == str(len(ref_vals)) or \
                (ref_hdr[0] == fast_hdr[0])
            fp_ok = ref_hdr[1] == fast_hdr[1]
            vals_ok = ref_vals == fast_vals and len(ref_vals) == int(ref_hdr[0])
            ok = count_ok and fp_ok and vals_ok
            record = {
                "kind": kind, "seed": seed,
                "count": int(ref_hdr[0]),
                "fingerprint_ref": int(ref_hdr[1]),
                "fingerprint_fast": int(fast_hdr[1]),
                "values_compared": len(ref_vals),
                "fingerprint_match": fp_ok,
                "values_exact_match": vals_ok,
                "ok": ok,
            }
            report["checks"].append(record)
            status = "OK  " if ok else "FAIL"
            log(f"  [{status}] kind={kind} seed={seed:<8} n={record['count']:<4} "
                f"offsets={len(ref_vals):<4} fingerprint={'match' if fp_ok else 'DIFFER'} "
                f"itemwise={'exact' if vals_ok else 'MISMATCH'}")
            if not ok:
                failures.append(
                    f"output mismatch kind={kind} seed={seed} "
                    f"(count={ref_hdr[0]}/{fast_hdr[0]}, fp={ref_hdr[1]}/{fast_hdr[1]}, "
                    f"values_equal={vals_ok})")
                # Show first differing offset for diagnostics.
                for idx, (a, b) in enumerate(zip(ref_vals, fast_vals)):
                    if a != b:
                        log(f"      first difference at offset-table #{idx}: "
                            f"ref={a} fast={b}")
                        break

        section("5. Runtime gate: fast batch <= reference / 10 (same machine)")
        log(f"  repeats per trial={TIMING_REPEATS}, trials={TIMING_TRIALS}, "
            f"required speedup >= {SPEEDUP_REQUIRED:g}x")
        for kind, seed in TIMING_MATRIX:
            ref_meds, fast_meds = [], []
            ref_walls, fast_walls = [], []
            for trial in range(TIMING_TRIALS):
                rp = run_bench(REF_BIN, kind, seed, TIMING_REPEATS)
                fp = run_bench(FAST_BIN, kind, seed, TIMING_REPEATS)
                if rp.returncode != 0 or fp.returncode != 0:
                    raise VerifyError(f"timing run failed kind={kind} seed={seed}")
                ref_meds.append(float(rp.stdout.splitlines()[0].split()[2]))
                fast_meds.append(float(fp.stdout.splitlines()[0].split()[2]))
            ref_ms = statistics.median(ref_meds)
            fast_ms = statistics.median(fast_meds)
            speedup = ref_ms / fast_ms if fast_ms > 0 else float("inf")
            budget_ms = ref_ms / SPEEDUP_REQUIRED
            passed = fast_ms <= budget_ms
            record = {
                "kind": kind, "seed": seed,
                "reference_median_ms": round(ref_ms, 4),
                "fast_median_ms": round(fast_ms, 4),
                "reference_trial_medians_ms": [round(x, 4) for x in ref_meds],
                "fast_trial_medians_ms": [round(x, 4) for x in fast_meds],
                "speedup_x": round(speedup, 2),
                "budget_ms_ref_over_10": round(budget_ms, 4),
                "gate_pass": passed,
            }
            report["timing"].append(record)
            log(f"  kind={kind} seed={seed}: ref={ref_ms:8.3f} ms "
                f"fast={fast_ms:7.4f} ms  speedup={speedup:6.1f}x  "
                f"budget(<=ref/10)={budget_ms:7.3f} ms  "
                f"[{'PASS' if passed else 'FAIL'}]")
            if not passed:
                failures.append(
                    f"performance gate failed kind={kind} seed={seed}: "
                    f"fast={fast_ms:.4f} ms > ref/10={budget_ms:.4f} ms "
                    f"(speedup {speedup:.2f}x < {SPEEDUP_REQUIRED:g}x)")

        section("6. Summary")
        n_checks = len(report["checks"])
        n_ok = sum(1 for c in report["checks"] if c["ok"])
        n_timing = len(report["timing"])
        n_timing_ok = sum(1 for t in report["timing"] if t["gate_pass"])
        log(f"  correctness configs : {n_ok}/{n_checks} exact")
        log(f"  timing gates        : {n_timing_ok}/{n_timing} within 1/10 budget")
        if failures:
            report["passed"] = False
            log("\nVERIFY_FAIL:")
            for f in failures:
                log("  - " + f)
            verdict = 1
        else:
            report["passed"] = True
            best = max(report["timing"], key=lambda t: t["speedup_x"])
            worst = min(report["timing"], key=lambda t: t["speedup_x"])
            log(f"  observed speedup range: {worst['speedup_x']:.1f}x "
                f"(kind={worst['kind']},seed={worst['seed']}) .. "
                f"{best['speedup_x']:.1f}x (kind={best['kind']},seed={best['seed']})")
            log("\nVERIFY_OK: all offsets exact and the 1/10 runtime rule holds.")
            verdict = 0

    except VerifyError as exc:
        report["passed"] = False
        failures.append(str(exc))
        log(f"\nVERIFY_FAIL: {exc}")
        verdict = 1
    except subprocess.TimeoutExpired as exc:
        report["passed"] = False
        failures.append(f"timeout: {exc}")
        log(f"\nVERIFY_FAIL: timeout while running {exc.cmd if hasattr(exc, 'cmd') else 'subprocess'}")
        verdict = 1
    except Exception as exc:  # noqa: BLE001 - top-level verification guard
        report["passed"] = False
        failures.append(f"unexpected error: {type(exc).__name__}: {exc}")
        log(f"\nVERIFY_FAIL: unexpected error: {type(exc).__name__}: {exc}")
        verdict = 1

    report["failures"] = failures
    BUILD.mkdir(exist_ok=True)
    report_path = BUILD / "verify_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    log(f"\nObserved values written to {report_path}")
    return verdict


if __name__ == "__main__":
    sys.exit(main())
