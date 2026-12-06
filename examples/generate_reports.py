#!/usr/bin/env python3
"""为内置合成场景生成 JSON / Markdown / HTML 复核报告（离线）。

用法（在工作区根目录）::

    python3 examples/generate_reports.py

输出到 ``examples/out/``。所有数据均为虚构合成数据。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 允许直接以脚本方式运行时找到工作区根目录下的 evidence_compare 包。
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evidence_compare.factory import (  # noqa: E402
    ambiguity_scenario,
    comprehensive_scenario,
    interleaving_scenario,
    reference_mismatch_scenario,
    text_mismatch_scenario,
    unresolvable_contention_scenario,
)
from evidence_compare.matcher import compare  # noqa: E402
from evidence_compare.render import render_html, render_markdown, report_to_json  # noqa: E402

SCENARIOS = {
    "01_comprehensive_normal": comprehensive_scenario,
    "02_ambiguity_two_landings": ambiguity_scenario,
    "03_interleaving_uniqueness": interleaving_scenario,
    "04_unresolvable_contention": unresolvable_contention_scenario,
    "05_text_mismatch": text_mismatch_scenario,
    "06_reference_mismatch": reference_mismatch_scenario,
}


def main() -> int:
    outdir = ROOT / "examples" / "out"
    outdir.mkdir(parents=True, exist_ok=True)
    for name, factory in SCENARIOS.items():
        scenario = factory()
        report = compare(scenario)
        (outdir / f"{name}.scenario.json").write_text(
            json.dumps(scenario.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (outdir / f"{name}.report.json").write_text(
            report_to_json(report), encoding="utf-8"
        )
        (outdir / f"{name}.report.md").write_text(
            render_markdown(report), encoding="utf-8"
        )
        (outdir / f"{name}.report.html").write_text(
            render_html(report), encoding="utf-8"
        )
        print(
            f"{name}: feasible={report.feasible} solutions={report.solution_count} "
            f"determined={len(report.determined)} ambiguous={len(report.ambiguous)}"
        )
    print(f"报告已生成于 {outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
