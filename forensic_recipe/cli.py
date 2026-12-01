"""命令行入口：

    python3 -m forensic_recipe.cli path/to/case.json [--json] [--out report.json]

默认输出中文文本报告；``--json`` 输出机器可读 JSON（与 ``--out`` 配合
可同时落盘）。分析本身完成时退出码为 0（包括“整次测量矛盾”，因为那是
一种有效结论）；输入/用法错误退出码为 2。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .enumeration import analyze_case, render_text_report
from .io import CaseFormatError, load_case, save_result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="forensic_recipe.cli",
        description="墨迹配方同源性取证：联合枚举配方与共享校准并给出四分类结论。",
    )
    p.add_argument("case_path", help="案件 JSON 文件路径")
    p.add_argument("--json", action="store_true", help="输出 JSON 报告而非中文文本")
    p.add_argument("--out", help="把 JSON 报告写入指定路径（无论是否 --json）")
    p.add_argument(
        "--no-evidence",
        action="store_true",
        help="JSON 报告中省略逐卡逐波段证据（仍保留见证证据）",
    )
    return p


def run(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        case = load_case(args.case_path)
        result = analyze_case(case)
    except (CaseFormatError, ValueError, KeyError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    if args.out:
        out_path = Path(args.out)
        save_result(result, out_path)
        print(f"[已写入 JSON 报告] {out_path}", file=sys.stderr)

    if args.json:
        payload = result.to_dict(include_evidence=not args.no_evidence)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_text_report(result))
    return 0


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
