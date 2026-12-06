"""独立暴力预言机：用最直白的三层枚举 (P, k, s) + 逐行比较求解。

与 projector_verify.engine 的区间算法相互独立，仅用于测试交叉核对。
"""

from __future__ import annotations

from projector_verify.model import Case


def brute_force(case: Case) -> dict[tuple[int, int], dict[str, list[int]]]:
    """返回 {(P,k): {数据集名: [全部可行相位 s, ...]}}。

    遮挡行跳过；拍数范围沿用 case.beat_bounds。
    """
    result: dict[tuple[int, int], dict[str, list[int]]] = {}
    datasets = case.datasets()
    for period in case.period_range.periods():
        k_min, k_max = case.beat_bounds.clamp(period)
        for beats in range(k_min, k_max + 1):
            phases_by_dataset: dict[str, list[int]] = {}
            joint_ok = True
            for segment in datasets:
                feasible_phases: list[int] = []
                for phase in range(period):
                    ok = True
                    for row in segment.rows:
                        if row.occluded:
                            continue
                        predicted = (row.time_us % period - phase) % period < beats
                        if predicted != row.bright:
                            ok = False
                            break
                    if ok:
                        feasible_phases.append(phase)
                if not feasible_phases:
                    joint_ok = False
                    break
                phases_by_dataset[segment.name] = feasible_phases
            if joint_ok:
                result[(period, beats)] = phases_by_dataset
    return result


def candidate_key_set(report) -> set[tuple[int, int]]:
    return {(c.period, c.beats) for c in report.candidates}
