"""命令行入口：

    python3 -m evidence_compare.cli compare scenario.json \
        [--json report.json] [--markdown report.md] [--html report.html]
    python3 -m evidence_compare.cli demo [--outdir examples/out]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .factory import comprehensive_scenario
from .matcher import compare
from .model import Scenario, ScenarioError
from .render import render_html, render_markdown, report_to_json


def _cmd_compare(args: argparse.Namespace) -> int:
    try:
        scenario = Scenario.from_json_file(args.scenario)
    except (ScenarioError, FileNotFoundError, ValueError) as exc:
        print(f"[输入错误] {exc}", file=sys.stderr)
        return 2
    if args.max_solutions is not None:
        scenario.options = type(scenario.options)(
            max_solutions=args.max_solutions,
            max_span_blocks=scenario.options.max_span_blocks,
            require_same_column_namespace=scenario.options.require_same_column_namespace,
        )
    report = compare(scenario)

    if args.json:
        Path(args.json).write_text(report_to_json(report), encoding="utf-8")
    if args.markdown:
        Path(args.markdown).write_text(render_markdown(report), encoding="utf-8")
    if args.html:
        Path(args.html).write_text(render_html(report), encoding="utf-8")

    print(f"场景: {report.title}")
    print(f"可行(存在共同解释): {report.feasible}")
    print(f"可行解释数: {report.solution_count}；枚举完整: {report.complete}")
    print(f"归属确定: {[a.declaration_id for a in report.determined]}")
    print(f"存在分歧: {[a.declaration_id for a in report.ambiguous]}")
    for amb in report.ambiguous:
        for i, alt in enumerate(amb.alternatives, 1):
            p = alt.primary
            print(f"  - {amb.declaration_id} 候选{i}: 第{p.page}页 第{p.column}栏 框{p.box} "
                  f"块{p.block_id}  {p.review_url}")
    for diag in report.diagnostics:
        print(f"[诊断] {diag}")
    if not (args.json or args.markdown or args.html):
        print(render_markdown(report))
    return 0 if report.feasible else 1


def _cmd_demo(args: argparse.Namespace) -> int:
    scenario = comprehensive_scenario()
    report = compare(scenario)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "demo_scenario.json").write_text(
        __import__("json").dumps(scenario.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (outdir / "demo_report.json").write_text(report_to_json(report), encoding="utf-8")
    (outdir / "demo_report.md").write_text(render_markdown(report), encoding="utf-8")
    (outdir / "demo_report.html").write_text(render_html(report), encoding="utf-8")
    print(f"demo 报告已写入 {outdir.resolve()}")
    print(f"feasible={report.feasible} solutions={report.solution_count} "
          f"determined={[a.declaration_id for a in report.determined]} "
          f"ambiguous={[a.declaration_id for a in report.ambiguous]}")
    return 0 if report.feasible else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m evidence_compare.cli",
        description="电子存证：栏流与脚注归属比对模块（离线、纯标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_cmp = sub.add_parser("compare", help="对场景 JSON 执行比对")
    p_cmp.add_argument("scenario", help="场景 JSON 文件路径")
    p_cmp.add_argument("--json", dest="json", help="输出结构化 JSON 报告路径")
    p_cmp.add_argument("--markdown", dest="markdown", help="输出 Markdown 报告路径")
    p_cmp.add_argument("--html", dest="html", help="输出可点击复核的 HTML 报告路径")
    p_cmp.add_argument("--max-solutions", type=int, default=None, help="可行解释枚举上限")
    p_cmp.set_defaults(func=_cmd_compare)

    p_demo = sub.add_parser("demo", help="用内置综合合成场景生成示例报告")
    p_demo.add_argument("--outdir", default="examples/out", help="输出目录")
    p_demo.set_defaults(func=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
