#!/usr/bin/env python3
"""本地合成数据验证驱动：对全部场景执行联合枚举，产出 validation/ 证据。

用法（从仓库根目录）：
    python3 scripts/run_validation.py

输出：
    validation/scenario_summary.json   机器可读的逐场景实测结果
    validation/scenario_summary.md     人读验证范围与结果表
退出码：全部场景状态符合预期时为 0，否则为 1。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from forensic_recipe.enumeration import analyze_case, fit_ink_standalone  # noqa: E402
from forensic_recipe.synthetic import (  # noqa: E402
    SCENARIO_NAMES,
    build_scenario,
    with_deterministic_noise,
)

OUT_DIR = ROOT / "validation"


def witness_brief(w) -> dict | None:
    if w is None:
        return None
    return {
        "kind": w.kind,
        "calibration": w.calibration.to_dict(),
        "recipes": {k: str(v) for k, v in w.recipes.items()},
        "all_compatible": w.all_compatible(),
        "max_exact_residual": max(
            (ev.max_exact_abs_residual for ev in w.evidence), default=0.0
        ),
    }


def main() -> int:
    OUT_DIR.mkdir(exist_ok=True)
    rows = []
    all_match = True

    for name in SCENARIO_NAMES:
        case, expectation = build_scenario(name)
        t0 = time.perf_counter()
        result = analyze_case(case)
        elapsed = time.perf_counter() - t0
        match = result.status == expectation["expected_status"]
        all_match &= match

        row = {
            "scenario": name,
            "description": expectation.get("description", ""),
            "expected_status": expectation["expected_status"],
            "actual_status": result.status,
            "actual_status_zh": result.status_zh,
            "match": match,
            "elapsed_seconds": round(elapsed, 4),
            "counts": result.counts,
            "feasible_calibrations": [c.to_dict() for c in result.feasible_calibrations],
            "same_witness": witness_brief(result.same_witness),
            "different_witness": witness_brief(result.different_witness),
            "contradiction_stage": result.contradiction.stage if result.contradiction else None,
        }

        # 两个交错陷阱额外记录“单独拟合”的实测基线
        if name == "twist_switch_contradiction":
            baseline = {}
            for ink in ("ink_A", "ink_B"):
                sa = fit_ink_standalone(case, ink)
                baseline[ink] = {
                    "unique_recipe": str(sa.unique_recipe()) if sa.unique_recipe() else None,
                    "recipe_set": [str(r) for r in sa.recipes],
                    "calibrations": [c.to_dict() for c in sa.calibrations],
                }
            row["standalone_baseline"] = baseline
        if name == "twist_alias_flip":
            from forensic_recipe.enumeration import fit_ink_under_calibration
            from forensic_recipe.model import Calibration
            c_x = Calibration(2.0, 0.0)
            row["standalone_fixed_cal_cX"] = {
                ink: [str(r) for r in fit_ink_under_calibration(case, ink, c_x)]
                for ink in ("ink_A", "ink_B")
            }

        rows.append(row)
        flag = "PASS" if match else "FAIL"
        print(
            f"[{flag}] {name:32s} expected={expectation['expected_status']:28s} "
            f"actual={result.status:28s} {elapsed:6.3f}s"
        )

    # 噪声稳健性附加验证
    noisy_case = with_deterministic_noise(build_scenario("same_recipe")[0])
    t0 = time.perf_counter()
    noisy_res = analyze_case(noisy_case)
    noisy_dt = time.perf_counter() - t0
    noise_match = noisy_res.status == "necessarily_same" and noisy_res.same_witness.all_compatible()
    all_match &= noise_match
    noise_row = {
        "scenario": "noise_robust_extra",
        "expected_status": "necessarily_same",
        "actual_status": noisy_res.status,
        "match": noise_match,
        "elapsed_seconds": round(noisy_dt, 4),
        "feasible_calibrations": [c.to_dict() for c in noisy_res.feasible_calibrations],
        "same_witness": witness_brief(noisy_res.same_witness),
    }
    rows.append(noise_row)
    print(f"[{'PASS' if noise_match else 'FAIL'}] {'noise_robust_extra':32s} "
          f"expected=necessarily_same                 actual={noisy_res.status:28s} {noisy_dt:6.3f}s")

    summary = {
        "python": sys.version.split()[0],
        "total_scenarios": len(rows),
        "all_match": all_match,
        "rows": rows,
    }
    (OUT_DIR / "scenario_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    md = ["# 合成场景实测验证摘要", "",
          f"- Python: {sys.version.split()[0]}（纯标准库）",
          f"- 场景数: {len(rows)}；全部符合预期: **{all_match}**", "",
          "| 场景 | 预期结论 | 实测结论 | 一致 | 耗时(s) | 可行校准 |",
          "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        cals = "; ".join(
            f"g={c['gain']:g},d={c['dark']:g}"
            for c in r.get("feasible_calibrations", [])
        ) or "无"
        md.append(
            f"| `{r['scenario']}` | {r['expected_status']} | {r['actual_status']} "
            f"({'{:s}'.format('是' if r['match'] else '否')}) | {'✅' if r['match'] else '❌'} "
            f"| {r['elapsed_seconds']:.3f} | {cals} |"
        )
    md += ["", "## 关键见证", ""]
    for r in rows:
        w = r.get("same_witness") or r.get("different_witness")
        if w:
            md.append(
                f"- `{r['scenario']}`: 校准 {w['calibration']}；"
                f"配方 {w['recipes']}；代回相容={w['all_compatible']}；"
                f"最大精确残差={w['max_exact_residual']:.2e}"
            )
    (OUT_DIR / "scenario_summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n证据已写入 {OUT_DIR / 'scenario_summary.json'} 与 scenario_summary.md")
    return 0 if all_match else 1


if __name__ == "__main__":
    raise SystemExit(main())
