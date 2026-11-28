"""命令行入口：对合成状态表执行验收并输出 JSON 报告。

用法::

    python3 -m handover_acceptance.cli <state_table.json> [-o report.json]

退出码：存在 error 级 finding 时为 1，否则为 0（warning 不导致失败）。
"""

from __future__ import annotations

import argparse
import json
import sys

from .acceptance import SEVERITY_ERROR, evaluate_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="交接清单验收：基于合成状态表计算可见/高密级字段范围与规则修订项"
    )
    parser.add_argument("state_table", help="合成状态表 JSON 路径")
    parser.add_argument(
        "-o",
        "--output",
        help="报告输出路径（默认打印到标准输出）",
        default=None,
    )
    args = parser.parse_args(argv)

    report = evaluate_file(args.state_table)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.write("\n")
    else:
        print(rendered)

    has_error = report["summary"]["findings_error"] > 0
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
