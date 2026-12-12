"""本地核验入口：/usr/local/bin/python3 verify.py

核验内容
--------
1. 静态片段可复核：手工构造的小序列（含并列值、单窗口、全平台、严格单调等），
   对照独立的参考实现（纯 Python，复刻 S17.py 的口径）逐一核对。
2. 逐窗口径一致：在多种子、两档规模（55 点 / 95000 点含 2**55 高位整数）上，
   对随题 S17.py 生成的同一记录比较自然对数熵，要求相对误差 <= 1e-10
   （全平台等熵为 0 的退化情形改用绝对误差）。
3. 运行指标：95000 点整段单线程计时，本实现用时不得超过同机参考用时的 1/5。

任一核验失败则以非零状态码退出；全部通过输出观测值 JSON 摘要。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections import Counter
from statistics import median
from time import perf_counter_ns

# 单线程：在导入 numpy 之前限制线程池，保证计时口径为整段单线程。
for _var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_var, "1")

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REL_TOL = 1e-10
SPEED_RATIO_LIMIT = 1.0 / 5.0
SEEDS = (1, 2, 3, 17, 42, 123, 2024)


def _load_module(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reference_entropy(x) -> float:
    """独立参考实现：逐窗口稳定排序 + Counter 直方图，复刻 S17.py 口径。"""
    n = len(x)
    m = n - 4
    if m <= 0:
        return 0.0
    hist = np.array(
        list(
            Counter(
                tuple(sorted(range(5), key=lambda k: int(x[i + k])))
                for i in range(m)
            ).values()
        ),
        dtype=float,
    )
    p = hist / hist.sum()
    return float(-np.sum(p * np.log(p)))


def make_record(tier: int, seed: int) -> np.ndarray:
    """与 S17.py fixture 完全相同的记录生成方式。"""
    rng = np.random.default_rng(seed)
    n = 55 if not tier else 95000
    data = rng.integers(-5, 6, n, dtype=np.int64)
    if tier:
        data[::7] = 2 ** 55
    return data


def entropy_close(observed: float, expected: float) -> tuple[bool, float]:
    if expected == 0.0:
        return observed == 0.0, abs(observed - expected)
    rel = abs(observed - expected) / abs(expected)
    return rel <= REL_TOL, rel


def main() -> int:
    sys.path.insert(0, HERE)
    solution = _load_module(
        "ordinal_entropy", os.path.join(HERE, "ordinal_entropy.py")
    )
    s17 = _load_module("S17", os.path.join(HERE, "S17.py"))

    failures: list[str] = []
    observations: dict[str, object] = {"tolerance": REL_TOL, "tests": []}

    # ---- 1. 静态片段：手工可复核的边界情形 --------------------------------
    static_cases = [
        # (名称, 序列, 说明)
        ("single_window_strict", np.array([5, 6, 7, 8, 9], dtype=np.int64),
         "n=5 仅一个窗口，唯一序型 -> 熵 0"),
        ("single_window_ties", np.array([3, 3, 3, 3, 3], dtype=np.int64),
         "n=5 全并列，稳定排序保持原位 (0,1,2,3,4) -> 熵 0"),
        ("all_plateau", np.array([7] * 20, dtype=np.int64),
         "长平台，所有窗口同一序型 -> 熵 0"),
        ("strictly_increasing", np.arange(10, dtype=np.int64),
         "严格单调，全部窗口序型 (0,1,2,3,4) -> 熵 0"),
        ("strictly_decreasing", np.arange(10, 0, -1, dtype=np.int64),
         "严格单调递减，全部窗口序型 (4,3,2,1,0) -> 熵 0"),
        ("two_patterns_half", np.array([1, 2, 3, 4, 5, 0], dtype=np.int64),
         "两个窗口各占一半 -> ln(2)"),
        ("ties_keep_positions", np.array([2, 1, 1, 2, 1, 0, 0], dtype=np.int64),
         "含并列值，按原始位置破平"),
        ("high_integers", np.array([2 ** 60, 2 ** 55, -2 ** 60, 0, 2 ** 55,
                                    2 ** 60, -1], dtype=np.int64),
         "高位整数为有效测量，精确比较"),
        ("short_four", np.array([1, 2, 3, 4], dtype=np.int64),
         "n<5 无完整窗口 -> 熵 0"),
        ("short_empty", np.array([], dtype=np.int64),
         "空序列 -> 熵 0"),
    ]
    for name, seq, note in static_cases:
        got = solution.ordinal_pattern_entropy(seq)
        want = reference_entropy(seq)
        ok, err = entropy_close(got, want)
        record = {"case": name, "got": got, "expected": want,
                  "error": err, "note": note}
        observations["tests"].append(record)
        if not ok:
            failures.append(f"静态片段 {name}: got={got}, expected={want}, err={err}")

    # ln(2) 这个解析值额外显式核对
    ln2_case = solution.ordinal_pattern_entropy(
        np.array([1, 2, 3, 4, 5, 0], dtype=np.int64)
    )
    if abs(ln2_case - np.log(2)) > REL_TOL:
        failures.append(f"ln(2) 解析核对失败: {ln2_case} vs {float(np.log(2))}")

    # 输入校验
    try:
        solution.ordinal_pattern_entropy(np.zeros((2, 5), dtype=np.int64))
        failures.append("二维输入未抛出 ValueError")
    except ValueError:
        pass

    # ---- 2. 多种子、两档规模，对照 S17.py 逐窗参考 -------------------------
    cross_checks = []
    for tier in (0, 1):
        for seed in SEEDS:
            data = make_record(tier, seed)
            _, s17_ref = s17.fixture(np.random.default_rng(seed), tier)
            expected = float(np.asarray(s17_ref())[0])
            got = solution.ordinal_pattern_entropy(data)
            ok, err = entropy_close(got, expected)
            cross_checks.append({"tier": tier, "seed": seed, "n": data.size,
                                 "got": got, "expected": expected,
                                 "relative_error": err, "pass": ok})
            if not ok:
                failures.append(
                    f"tier={tier} seed={seed}: got={got!r}, "
                    f"expected={expected!r}, relerr={err:.3e}"
                )
    observations["cross_checks"] = cross_checks
    observations["max_relative_error"] = max(
        c["relative_error"] for c in cross_checks
    )

    # ---- 3. 单线程计时：本实现 vs 同机参考，95000 点 -----------------------
    big = make_record(1, 17)
    _, s17_ref = s17.fixture(np.random.default_rng(17), 1)

    # 预热（分配器、缓存），随后取多次中位数。
    solution.ordinal_pattern_entropy(big)
    s17_ref()

    repeats = 7
    sol_times, ref_times = [], []
    for _ in range(repeats):
        t0 = perf_counter_ns()
        sol_value = solution.ordinal_pattern_entropy(big)
        sol_times.append((perf_counter_ns() - t0) / 1e6)

        t0 = perf_counter_ns()
        ref_value = float(np.asarray(s17_ref())[0])
        ref_times.append((perf_counter_ns() - t0) / 1e6)

    sol_med, ref_med = median(sol_times), median(ref_times)
    ratio = sol_med / ref_med
    observations["timing_ms"] = {
        "solution_median": sol_med,
        "reference_median": ref_med,
        "solution_runs": sol_times,
        "reference_runs": ref_times,
        "ratio": ratio,
        "limit": SPEED_RATIO_LIMIT,
        "threads": 1,
    }
    if ratio > SPEED_RATIO_LIMIT:
        failures.append(
            f"用时超标: 本实现 {sol_med:.3f}ms / 参考 {ref_med:.3f}ms "
            f"= {ratio:.3f} > 1/5"
        )

    # 计时轮次内结果仍须与参考一致
    ok, err = entropy_close(sol_value, ref_value)
    if not ok:
        failures.append(f"计时轮结果不一致: {sol_value!r} vs {ref_value!r}")

    observations["all_passed"] = not failures
    observations["failures"] = failures
    print(json.dumps(observations, ensure_ascii=False, indent=2))

    if failures:
        print("\n核验失败：", file=sys.stderr)
        for item in failures:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(
        f"\n全部通过：最大相对误差 {observations['max_relative_error']:.2e} "
        f"(<= {REL_TOL:.0e})，计时比 {ratio:.3f} (<= {SPEED_RATIO_LIMIT:.2f})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
