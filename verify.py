#!/usr/bin/env python3
"""本地核验入口：编译随题基准 N03.cpp 与本项目实现 solution.cpp，
逐值比对输出（含边界/失败情形），并校核运行指标：
82500 条混合请求的总用时不得超过同机基准的 1/20。

用法: /usr/local/bin/python3 verify.py
失败时返回非零。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, ".build")
REF_SRC = os.path.join(ROOT, "N03.cpp")
SOL_SRC = os.path.join(ROOT, "solution.cpp")
REF_BIN = os.path.join(BUILD, "n03_ref")
SOL_BIN = os.path.join(BUILD, "n03_sol")

# (variant, seed) 覆盖：小规模、7.5万槽正向、反向（大批请求偏向相同起点）
CORRECTNESS_CASES = [(0, 17), (1, 17), (2, 17), (1, 7), (2, 7), (1, 12345), (2, 12345)]
TIMING_VARIANTS = [1, 2]  # 82500 条请求的变体
TIMING_REPEATS = 5
SPEEDUP_REQUIRED = 20.0

failures = []


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def compile_all():
    os.makedirs(BUILD, exist_ok=True)
    for src, bin_ in ((REF_SRC, REF_BIN), (SOL_SRC, SOL_BIN)):
        r = run(["c++", "-O2", "-std=c++17", "-o", bin_, src])
        if r.returncode != 0:
            print(f"编译失败: {src}\n{r.stderr}")
            sys.exit(1)


def parse_main_line(stdout):
    # 第一行: <count> <fingerprint> <median_ms>
    parts = stdout.splitlines()[0].split()
    return int(parts[0]), int(parts[1]), float(parts[2])


def check_correctness():
    for variant, seed in CORRECTNESS_CASES:
        ref = run([REF_BIN, str(variant), str(seed), "3", "all"])
        sol = run([SOL_BIN, str(variant), str(seed), "3", "all"])
        if ref.returncode != 0 or sol.returncode != 0:
            failures.append(f"variant={variant} seed={seed}: 进程返回码 ref={ref.returncode} sol={sol.returncode}")
            continue
        rc, rf, _ = parse_main_line(ref.stdout)
        sc, sf, _ = parse_main_line(sol.stdout)
        ref_vals = ref.stdout.splitlines()[1].split() if len(ref.stdout.splitlines()) > 1 else []
        sol_vals = sol.stdout.splitlines()[1].split() if len(sol.stdout.splitlines()) > 1 else []
        ok = (rc == sc) and (rf == sf) and (ref_vals == sol_vals)
        n_fail = sum(1 for v in sol_vals if v == "-1")
        status = "OK " if ok else "FAIL"
        print(f"[{status}] variant={variant} seed={seed}: 请求数={sc} 指纹={sf} "
              f"逐值一致={ref_vals == sol_vals} (-1 失败请求数={n_fail})")
        if not ok:
            failures.append(f"variant={variant} seed={seed}: 输出不一致 "
                            f"(ref count={rc} fp={rf}; sol count={sc} fp={sf})")


def check_timing():
    for variant in TIMING_VARIANTS:
        ref = run([REF_BIN, str(variant), "17", str(TIMING_REPEATS)])
        sol = run([SOL_BIN, str(variant), "17", str(TIMING_REPEATS)])
        if ref.returncode != 0 or sol.returncode != 0:
            failures.append(f"计时 variant={variant}: 进程返回码 ref={ref.returncode} sol={sol.returncode}")
            continue
        _, _, ref_ms = parse_main_line(ref.stdout)
        _, _, sol_ms = parse_main_line(sol.stdout)
        limit = ref_ms / SPEEDUP_REQUIRED
        ok = sol_ms <= limit
        status = "OK " if ok else "FAIL"
        print(f"[{status}] variant={variant} 82500条请求: 基准中位={ref_ms:.3f}ms "
              f"本实现中位={sol_ms:.3f}ms 上限(基准/20)={limit:.3f}ms "
              f"加速比={ref_ms / max(sol_ms, 1e-9):.1f}x")
        if not ok:
            failures.append(f"variant={variant}: 用时 {sol_ms:.3f}ms 超过上限 {limit:.3f}ms")


def main():
    compile_all()
    print("== 正确性（逐值比对，含 -1 失败与窄区间边界） ==")
    check_correctness()
    print("== 运行指标（82500 条混合请求，上限为同机基准的 1/20） ==")
    check_timing()
    if failures:
        print("\n核验失败:")
        for f in failures:
            print("  -", f)
        return 1
    print("\n核验通过：输出与基准逐值一致，且总用时不超过基准的 1/20。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
