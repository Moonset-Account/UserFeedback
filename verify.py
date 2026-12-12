"""本地核验入口: /usr/local/bin/python3 verify.py

对照随题参考 S15.py 校验项目实现 solution.py:
  1. 正确性: 多个 tier / 种子下, 整条生存曲线与汇总须与参考一致,
     相对误差不超过 2e-11;
  2. 性能: 在 6200 条观测 (tier 1) 负载上, 返回整条曲线和汇总的
     单线程中位耗时不得超过参考基准的五分之一。

观测值以 JSON 打印; 任一核验失败时以非零码退出。
"""

import json
import sys
from statistics import median
from time import perf_counter_ns

import numpy as np

import S15
import solution

REL_TOL = 2e-11
SPEED_BUDGET = 1.0 / 5.0
REPEATS = 15


def timed_median_ms(fn, repeat):
    readings = []
    for _ in range(repeat):
        start = perf_counter_ns()
        fn()
        readings.append((perf_counter_ns() - start) / 1e6)
    return median(readings)


def check_case(tier, seed):
    data, reference = S15.fixture(np.random.default_rng(seed), tier)
    expected = np.asarray(reference(), dtype=float)
    got = np.asarray(solution.solve(data), dtype=float)
    if got.shape != expected.shape:
        return dict(tier=tier, seed=seed, ok=False,
                    error=f"shape {got.shape} != {expected.shape}")
    abs_err = np.abs(got - expected)
    rel_err = abs_err / np.maximum(np.abs(expected), 1e-300)
    max_rel = float(rel_err.max()) if rel_err.size else 0.0
    ok = bool(max_rel <= REL_TOL)
    return dict(tier=tier, seed=seed, ok=ok, n=int(data["n"]),
                n_events=int(len(data["event"])), max_rel_err=max_rel,
                max_abs_err=float(abs_err.max()) if abs_err.size else 0.0,
                tail_values=expected[-3:].tolist())


def main():
    failures = []
    observed = {"correctness": [], "performance": None}

    cases = [(0, 17), (0, 1), (1, 17), (1, 3), (1, 99), (2, 17), (2, 7)]
    for tier, seed in cases:
        rec = check_case(tier, seed)
        observed["correctness"].append(rec)
        print(json.dumps(rec, ensure_ascii=False))
        if not rec["ok"]:
            failures.append(f"correctness tier={tier} seed={seed}")

    # 性能核验: tier 1 (6200 条观测), 同刻重排负载
    data, reference = S15.fixture(np.random.default_rng(17), 1)
    ours = lambda: solution.solve(data)
    ours()  # 预热
    reference()
    ref_ms = timed_median_ms(reference, REPEATS)
    our_ms = timed_median_ms(ours, REPEATS)
    ratio = our_ms / ref_ms
    perf = dict(tier=1, n=int(data["n"]), repeats=REPEATS,
                reference_ms=ref_ms, observed_ms=our_ms,
                ratio=ratio, budget=SPEED_BUDGET, ok=bool(ratio <= SPEED_BUDGET))
    observed["performance"] = perf
    print(json.dumps(perf, ensure_ascii=False))
    if not perf["ok"]:
        failures.append("performance tier=1")

    if failures:
        print("FAIL: " + "; ".join(failures), file=sys.stderr)
        return 1
    print("PASS: all correctness and performance checks satisfied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
