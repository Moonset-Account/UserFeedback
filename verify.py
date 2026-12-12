#!/usr/local/bin/python3
"""Local verification entry point for the N07 reachability optimization.

This script:
  1. compiles the untouched published baseline N07.cpp, the optimized C++
     implementation in src/solution.cpp, and the exactness unit tests;
  2. runs targeted/random boundary tests against a simple DFS oracle;
  3. compares the optimized CLI's complete result vector and fingerprint with
     the published reference across small and 2700-node variants/seeds;
  4. measures the same in-benchmark steady-clock median used by N07 and
     checks the required single-threaded speedup: candidate <= baseline / 5.

It prints observations and exits non-zero if any check fails.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "build" / "verify"

REFERENCE_SOURCE = ROOT / "N07.cpp"
SOLUTION_SOURCE = ROOT / "src" / "solution.cpp"
TEST_SOURCE = ROOT / "tests" / "test_reachability.cpp"

REFERENCE_BINARY = BUILD_DIR / "N07_ref"
FAST_BINARY = BUILD_DIR / "N07_fast"
UNIT_BINARY = BUILD_DIR / "test_reachability"
REPORT_PATH = BUILD_DIR / "verify-report.json"

# The task requires no more than one fifth of the same-machine baseline time.
MAX_TIME_RATIO = 1.0 / 5.0
PERFORMANCE_ROUNDS = 3
BENCH_REPEATS = 7

FUNCTIONAL_CASES: tuple[tuple[int, int], ...] = (
    (0, 17),
    (0, 0),
    (0, 42),
    (0, 20261212),
    (1, 17),
    (1, 1),
    (1, 42),
    (1, 20261212),
    (2, 17),
    (2, 1),
    (2, 2),
    (2, 42),
    (2, 12345),
    (2, 20261212),
)

# kind=1: n=2700, seven dependencies per node.
# kind=2: n=2700, eleven dependencies per node (the headline N07 case).
PERFORMANCE_CASES: tuple[tuple[int, int], ...] = (
    (2, 17),
    (2, 42),
    (1, 17),
)


class VerifyError(RuntimeError):
    pass


@dataclass(frozen=True)
class N07Result:
    node_count: int
    fingerprint: int
    median_ms: float
    values: tuple[int, ...]


def log(message: str = "") -> None:
    print(message, flush=True)


def find_cxx() -> str:
    candidates: list[str] = []
    env_cxx = os.environ.get("CXX")
    if env_cxx:
        candidates.append(env_cxx)
    candidates.extend(
        [
            "clang++",
            "c++",
            "g++",
            "/usr/bin/clang++",
            "/usr/bin/g++",
            "/Applications/Xcode.app/Contents/Developer/Toolchains/"
            "XcodeDefault.xctoolchain/usr/bin/clang++",
        ]
    )

    for candidate in candidates:
        if "/" in candidate:
            path = Path(candidate)
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
        else:
            resolved = shutil.which(candidate)
            if resolved:
                return resolved

    raise VerifyError("no C++ compiler (clang++/c++/g++) was found")


def run_process(
    command: list[str], timeout: float = 180.0
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ""
        error = exc.stderr or ""
        raise VerifyError(
            f"command timed out after {timeout:.0f}s: {shlex.join(command)}\n"
            f"stdout:\n{output}\nstderr:\n{error}"
        ) from exc


def compile_binary(
    cxx: str, source: Path, output: Path, extra_flags: Optional[list[str]] = None
) -> None:
    command = [
        cxx,
        "-std=c++17",
        "-O2",
        "-Wall",
        "-Wextra",
        "-pedantic",
    ]
    if extra_flags:
        command.extend(extra_flags)
    command.extend(["-I", str(ROOT / "src"), str(source), "-o", str(output)])

    log(f"$ {shlex.join(command)}")
    result = run_process(command, timeout=300.0)
    if result.stdout.strip():
        log(result.stdout.rstrip())
    if result.stderr.strip():
        log(result.stderr.rstrip())
    if result.returncode != 0:
        raise VerifyError(
            f"compilation failed for {source.name} -> {output.name} "
            f"(exit {result.returncode})"
        )


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_n07(
    binary: Path,
    variant: int,
    seed: int,
    repeats: int = 1,
    print_mode: Optional[str] = "all",
) -> N07Result:
    command = [str(binary), str(variant), str(seed), str(repeats)]
    if print_mode is not None:
        command.append(print_mode)

    result = run_process(command, timeout=180.0)

    if result.returncode != 0:
        raise VerifyError(
            f"{binary.name} {command[1:]} exited with {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )

    lines = result.stdout.splitlines()
    if not lines:
        raise VerifyError(f"{binary.name} produced no stdout")

    header = lines[0].split()
    if len(header) < 3:
        raise VerifyError(
            f"{binary.name} produced an unparseable header: {lines[0]!r}"
        )

    try:
        node_count = int(header[0])
        fingerprint = int(header[1])
        median_ms = float(header[2])
    except ValueError as exc:
        raise VerifyError(f"cannot parse benchmark header {header!r}") from exc

    values: tuple[int, ...] = ()
    if print_mode == "all":
        if len(lines) < 2:
            raise VerifyError(f"{binary.name} did not print all result values")
        try:
            values = tuple(int(token) for token in lines[1].split())
        except ValueError as exc:
            raise VerifyError("cannot parse result vector") from exc
        if len(values) != node_count:
            raise VerifyError(
                f"{binary.name} printed {len(values)} values but header says "
                f"{node_count}"
            )

    return N07Result(
        node_count=node_count,
        fingerprint=fingerprint,
        median_ms=median_ms,
        values=values,
    )


def run_unit_tests() -> dict[str, object]:
    log("\n== 1. Boundary and randomized exactness tests ==")
    result = run_process([str(UNIT_BINARY)], timeout=180.0)
    if result.stdout.strip():
        log(result.stdout.rstrip())
    if result.stderr.strip():
        log(result.stderr.rstrip())
    if result.returncode != 0:
        raise VerifyError("C++ reachability unit tests failed")
    return {"command": str(UNIT_BINARY.relative_to(ROOT)), "status": "passed"}


def verify_functional() -> list[dict[str, object]]:
    log("\n== 2. Full-output comparison with preserved N07 reference ==")
    rows: list[dict[str, object]] = []
    failures = 0

    for variant, seed in FUNCTIONAL_CASES:
        reference = run_n07(REFERENCE_BINARY, variant, seed, 1, "all")
        optimized = run_n07(FAST_BINARY, variant, seed, 1, "all")

        matched = (
            reference.node_count == optimized.node_count
            == len(reference.values) == len(optimized.values)
            and reference.fingerprint == optimized.fingerprint
            and reference.values == optimized.values
        )

        first_difference: Optional[tuple[int, int, int]] = None
        if not matched:
            failures += 1
            for index, (expected, actual) in enumerate(
                zip(reference.values, optimized.values)
            ):
                if expected != actual:
                    first_difference = (index, expected, actual)
                    break

        row = {
            "variant": variant,
            "seed": seed,
            "node_count": reference.node_count,
            "fingerprint": reference.fingerprint,
            "values_match": matched,
            "reference_first_run_ms": reference.median_ms,
            "fast_first_run_ms": optimized.median_ms,
            "first_difference": first_difference,
        }
        rows.append(row)

        status = "MATCH" if matched else "MISMATCH"
        log(
            f"variant={variant} seed={seed:<10} n={reference.node_count:<4} "
            f"fingerprint={reference.fingerprint:<20} "
            f"values={len(reference.values):<4} {status} "
            f"[ref {reference.median_ms:9.4f} ms, "
            f"fast {optimized.median_ms:7.4f} ms]"
        )
        if first_difference is not None:
            log(f"  first difference at node {first_difference[0]}: "
                f"reference={first_difference[1]} optimized={first_difference[2]}")

    if failures:
        raise VerifyError(f"{failures} functional comparison case(s) failed")
    log(f"All {len(FUNCTIONAL_CASES)} CLI/full-vector comparison cases matched.")
    return rows


def verify_performance() -> tuple[list[dict[str, object]], dict[str, object]]:
    log("\n== 3. Same-machine performance measurement ==")
    log(
        "Metric: median of in-benchmark steady_clock work times; "
        f"{BENCH_REPEATS} runs per invocation, {PERFORMANCE_ROUNDS} paired rounds."
    )
    log(f"Requirement: optimized_ms <= reference_ms / 5 "
        f"(ratio <= {MAX_TIME_RATIO:.3f}).")

    rows: list[dict[str, object]] = []
    all_ratios: list[float] = []
    worst_ratio = 0.0

    for variant, seed in PERFORMANCE_CASES:
        case_ratios: list[float] = []
        for round_number in range(1, PERFORMANCE_ROUNDS + 1):
            reference = run_n07(
                REFERENCE_BINARY, variant, seed, BENCH_REPEATS, None
            )
            optimized = run_n07(
                FAST_BINARY, variant, seed, BENCH_REPEATS, None
            )
            if reference.median_ms <= 0.0:
                raise VerifyError("reference reported a non-positive timing")
            ratio = optimized.median_ms / reference.median_ms
            speedup = 1.0 / ratio if ratio > 0 else float("inf")
            case_ratios.append(ratio)
            all_ratios.append(ratio)
            worst_ratio = max(worst_ratio, ratio)

            row = {
                "variant": variant,
                "seed": seed,
                "round": round_number,
                "reference_median_ms": reference.median_ms,
                "fast_median_ms": optimized.median_ms,
                "ratio_fast_over_reference": ratio,
                "speedup": speedup,
            }
            rows.append(row)
            log(
                f"variant={variant} seed={seed:<6} round={round_number} "
                f"ref={reference.median_ms:8.4f} ms "
                f"fast={optimized.median_ms:7.4f} ms "
                f"ratio={ratio:7.4f} speedup={speedup:8.1f}x"
            )

        median_ratio = statistics.median(case_ratios)
        log(
            f"  -> variant={variant} seed={seed}: median ratio="
            f"{median_ratio:.4f}, median speedup={1.0 / median_ratio:.1f}x"
        )

    if worst_ratio > MAX_TIME_RATIO:
        raise VerifyError(
            f"performance requirement failed: worst measured work ratio "
            f"{worst_ratio:.4f} > {MAX_TIME_RATIO:.3f}"
        )

    summary = {
        "required_max_ratio": MAX_TIME_RATIO,
        "worst_ratio": worst_ratio,
        "median_all_ratios": statistics.median(all_ratios),
        "passed": True,
    }
    return rows, summary


def main() -> int:
    started = time.perf_counter()
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    log("== N07 reachability verification ==")
    log(f"root: {ROOT}")
    log(f"python: {sys.executable} ({platform.python_version()})")
    log(f"platform: {platform.platform()} ({platform.machine()})")
    log(f"logical CPUs visible: {os.cpu_count()}")

    if not REFERENCE_SOURCE.is_file():
        raise VerifyError(f"published reference material missing: {REFERENCE_SOURCE}")
    if not SOLUTION_SOURCE.is_file():
        raise VerifyError(f"project implementation missing: {SOLUTION_SOURCE}")
    if not TEST_SOURCE.is_file():
        raise VerifyError(f"test source missing: {TEST_SOURCE}")

    reference_hash = sha256_file(REFERENCE_SOURCE)
    log(f"preserved reference {REFERENCE_SOURCE.name} sha256={reference_hash}")
    git_executable = shutil.which("git")
    if git_executable:
        preservation = run_process(
            [git_executable, "-C", str(ROOT), "diff", "--exit-code", "--",
             "N07.cpp"],
            timeout=30.0,
        )
        if preservation.returncode == 1:
            raise VerifyError("N07.cpp was modified; the published reference "
                              "must be preserved unchanged")
        if preservation.returncode != 0:
            log("preservation check: unable to run git diff: "
                f"{preservation.stderr.strip()}")
        else:
            log("preservation check: N07.cpp matches the committed snapshot")
    else:
        log("preservation check: git not available; SHA-256 was recorded")

    cxx = find_cxx()
    log(f"C++ compiler: {cxx}")
    version = run_process([cxx, "--version"], timeout=30.0)
    if version.returncode == 0:
        log(version.stdout.splitlines()[0])

    log("\n== 0. Compiling project and reference ==")
    compile_binary(cxx, REFERENCE_SOURCE, REFERENCE_BINARY,
                   extra_flags=["-Wno-unused-parameter"])
    compile_binary(cxx, SOLUTION_SOURCE, FAST_BINARY)
    compile_binary(cxx, TEST_SOURCE, UNIT_BINARY, extra_flags=["-Isrc"])
    log("Compilation succeeded.")

    unit_report = run_unit_tests()
    functional_rows = verify_functional()
    performance_rows, performance_summary = verify_performance()

    elapsed = time.perf_counter() - started
    report = {
        "status": "PASS",
        "elapsed_seconds": round(elapsed, 3),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "cxx": cxx,
        "n07_reference_sha256": reference_hash,
        "unit_tests": unit_report,
        "functional_cases": functional_rows,
        "performance_rounds": performance_rows,
        "performance_summary": performance_summary,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")

    log("\n== VERIFICATION SUMMARY ==")
    log(f"Unit/boundary/random tests: PASS")
    log(f"Functional CLI comparisons: {len(functional_rows)}/{len(functional_rows)} matched")
    log(
        f"Performance: worst timed-work ratio="
        f"{performance_summary['worst_ratio']:.4f} "
        f"(limit {MAX_TIME_RATIO:.3f}); "
        f"median ratio={performance_summary['median_all_ratios']:.4f}"
    )
    log(f"Observation report: {REPORT_PATH.relative_to(ROOT)}")
    log(f"Total verify.py elapsed: {elapsed:.2f} s")
    log("VERIFY_RESULT: PASS")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerifyError as exc:
        log("\nVERIFY_RESULT: FAIL")
        log(f"VERIFY_FAILED: {exc}")
        raise SystemExit(1)
