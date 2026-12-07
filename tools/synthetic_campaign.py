#!/usr/bin/env python3
"""离线合成数据战役：在一组正常 / 边界 / 交错场景上构造、验收并核对精确最优。

仅使用标准库与本地合成数据；不访问网络、不安装依赖。

运行（在工作区根目录）：

    python3 tools/synthetic_campaign.py

退出码 0 表示所有场景通过验收且小深度 DP 与暴力枚举成本一致。
"""

from __future__ import annotations

import sys
import pathlib
from fractions import Fraction

# 允许从 tools/ 子目录直接运行时导入工作区中的 noise_table
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from noise_table import (  # noqa: E402
    analyze_retry_requirement,
    brute_force_optimal,
    build_plan,
    exact_optimize,
    make_spec,
    accept_plan,
)


def line(char: str = "-", width: int = 140) -> str:
    return char * width


def wpad(text: str, width: int) -> str:
    """按终端显示宽度（中文/全角占 2）左对齐补空格。"""
    import unicodedata

    visual = sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)
    return text + " " * max(0, width - visual)


def main() -> int:
    scenarios = [
        # name, spec kwargs, sim samples
        ("dyadic-1/2 L=1 eps=0", dict(counts=[1, 1], max_depth=1, tolerances="0"), 20000),
        ("rational-1/3,2/3 L=2 eps=0 (retry N=3)",
         dict(targets=[Fraction(1, 3), Fraction(2, 3)], max_depth=2, tolerances="0"), 30000),
        ("rare-1/7 L=3 eps=0 (retry necessary)",
         dict(counts=[1, 6], max_depth=3, tolerances="0"), 60000),
        ("uniform-3 L=2 eps=0", dict(counts=[1, 1, 1], max_depth=2, tolerances="0"), 30000),
        ("boundary eps=1/6 inclusive L=1",
         dict(targets=[Fraction(1, 3), Fraction(2, 3)], max_depth=1,
              tolerances=Fraction(1, 6)), 20000),
        ("decimal targets counts[3,7] L=4 eps=1/80",
         dict(counts=[3, 7], max_depth=4, tolerances="0.0125"), 30000),
        ("mixed per-class tolerances L=4",
         dict(counts=[1, 2, 3], max_depth=4,
              tolerances=[Fraction(0), Fraction(1, 100), Fraction(1, 100)]), 30000),
        ("larger synthetic counts[10,20,30,40] L=10 eps=.02 (heuristic)",
         dict(counts=[10, 20, 30, 40], max_depth=10, tolerances="0.02"), 20000),
        ("random-ish counts[7,3,5,2,9] L=6 eps=.04",
         dict(counts=[7, 3, 5, 2, 9], max_depth=6, tolerances=Fraction(1, 25)), 20000),
        ("deterministic single class L=4 eps=0",
         dict(counts=[12], max_depth=4, tolerances="0"), 5000),
    ]

    failures: list[str] = []
    print(line("="))
    print("noise_table 合成战役（全部输入为本地合成有理分布 / 固定种子仿真）")
    print(line("="))
    header = (wpad("场景", 40) + wpad("方法", 38) + wpad("最优", 6)
              + wpad("成本 B", 10) + wpad("P_i 精确值", 38) + "验收")
    print(header)
    print(line())

    for name, kwargs, samples in scenarios:
        spec = make_spec(name=name, **kwargs)
        plan = build_plan(spec)
        report = accept_plan(plan, simulate=True, samples=samples, seed=20261208)
        probs = "[" + ", ".join(str(p) for p in plan.probabilities) + "]"
        ok = "PASS" if report.accepted else "FAIL"
        print(wpad(name, 40) + wpad(plan.method, 38) + wpad(str(plan.optimal), 6)
              + wpad(str(plan.cost), 10) + wpad(probs, 38) + ok)
        if not report.accepted:
            failures.append(f"{name}: {report.issues}")
            print(report.summary())

    print(line("="))
    print("小深度 DP vs 独立暴力枚举（枚举全部 m^(2^L) 个深度-L 标签字）")
    print(line("="))
    cross_cases = [
        make_spec(counts=[1, 1], max_depth=1, tolerances="0"),
        make_spec(targets=[Fraction(1, 3), Fraction(2, 3)], max_depth=2, tolerances="0"),
        make_spec(counts=[1, 6], max_depth=3, tolerances="0"),
        make_spec(counts=[1, 1, 1], max_depth=2, tolerances="0"),
        make_spec(counts=[2, 3, 5], max_depth=3, tolerances=Fraction(1, 20)),
    ]
    for spec in cross_cases:
        dp = exact_optimize(spec, cross_check=False)
        brute = brute_force_optimal(spec)
        match = dp.plan.cost == brute.best_cost
        print(f"L={spec.max_depth} k={spec.num_categories} words={brute.words_enumerated:<7}"
              f"DP={dp.plan.cost!s:<8} brute={brute.best_cost!s:<8} MATCH={match}")
        if not match:
            failures.append(f"cross-check mismatch for {spec.to_dict()}")

    print(line("="))
    rare = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
    analysis = analyze_retry_requirement(rare, cross_check=False)
    print("稀有结果重试必要性分析 (counts=[1,6], L=3, eps=0):")
    print(f"  允许重试: feasible={analysis.with_retry.feasible} "
          f"cost={analysis.with_retry.plan.cost} P_rare={analysis.exact_probability(0)}")
    print(f"  禁止重试: feasible={analysis.without_retry.feasible}")
    print(f"  retry_required_for_feasibility={analysis.retry_required_for_feasibility}")
    if not analysis.retry_required_for_feasibility:
        failures.append("rare case should require retry")

    print(line("="))
    if failures:
        print(f"战役结果: FAIL ({len(failures)} 个问题)")
        for f in failures:
            print("  -", f)
        return 1
    print("战役结果: 全部通过 ✔（构造/验收/仿真/最优交叉核对）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
