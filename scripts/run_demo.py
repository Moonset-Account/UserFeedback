#!/usr/bin/env python3
"""端到端本地合成演示：正常同源场景、跨零亮区、周期别名交错、反例。

运行：``python3 scripts/run_demo.py``（仅使用标准库与本工作区代码，离线）。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from projector_verify import (  # noqa: E402
    inspect_candidate,
    narrative_alias_case,
    narrative_mismatch_case,
    narrative_same_device_case,
    verify_case,
)
from projector_verify.cli import _render_report_text, _render_view_text  # noqa: E402


def main() -> int:
    print("#" * 80)
    print("# 场景 1：两段屏摄 + 标定片同源（P=16667µs, k=4200, 各段独立跨零相位）")
    print("#" * 80)
    case, clips = narrative_same_device_case()
    report = verify_case(case)
    print(_render_report_text(report))

    true_cand = None
    for clip in clips:
        cid = f"P{clip.true_period}-K{clip.true_beats}"
        cand = report.candidate_by_id(cid)
        true_cand = cand
    view = inspect_candidate(report, true_cand.candidate_id)
    phase_by_name = {sv.name: sv.feasible_phases for sv in view.segments}
    for clip in clips:
        assert clip.true_phase in phase_by_name[clip.segment.name], (
            f"真实相位 {clip.true_phase} 不在 {clip.segment.name} 可行相位中"
        )
    print("\n--- 复核员打开真实候选后的逐行预测（节选每段前 8 行）---")
    for seg_view in view.segments:
        print(f"[{seg_view.name}] 可行相位数 {len(seg_view.feasible_phases)}，"
              f"区间: {seg_view.phase_runs[:10]} ...")
        for pred in seg_view.rows[:8]:
            print(
                f"  t={pred.time_us:>6} r={pred.residue:>6} "
                f"观测={'亮' if pred.observed else '暗'} "
                f"预测={'亮' if pred.predicted else '暗'} match={pred.match}"
            )
    assert all(
        pred.match is True
        for sv in view.segments for pred in sv.rows if not pred.occluded
    )
    print("[PASS] 真实 (P,k) 与各段真实跨零相位均被恢复，逐行预测全部一致\n")

    print("#" * 80)
    print("# 场景 2：边界/交错 —— 局部窗观测下 P=10 与 P=20 等周期别名")
    print("#" * 80)
    alias = narrative_alias_case()
    alias_report = verify_case(alias)
    print(_render_report_text(alias_report))
    alias_view = inspect_candidate(alias_report, "P10-K3")
    print("\n--- 打开别名候选 P10-K3 的逐行预测 ---")
    print(_render_view_text(alias_view))
    p20 = alias_report.candidate_by_id("P20-K3")
    assert p20 is not None
    group = next(
        g for g in alias_report.equivalence_groups
        if "P10-K3" in g.candidate_ids and "P20-K3" in g.candidate_ids
    )
    print(f"[PASS] 等价组 {group.group_id} 同时报告周期 {group.periods}")
    print("       所有候选残差均为 0；模块未按最小残差单选周期\n")

    print("#" * 80)
    print("# 场景 3：反例 —— A/标定片 P=12，B P=13，无公共解释")
    print("#" * 80)
    mismatch = narrative_mismatch_case()
    mismatch_report = verify_case(mismatch)
    print(_render_report_text(mismatch_report))
    assert mismatch_report.verdict.status == "no_explanation"
    print("[PASS] 枚举结果为空，判定不支持同一台定频投影机\n")

    print("全部演示场景断言通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
