"""``python -m bagquery check <problem.json>`` 命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from bagquery.checker import check_equivalence
from bagquery.io import load_problem


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bagquery",
        description="袋语义查询树等价对照：枚举约定输入范围并寻找最小反例。",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="对一个 JSON 题面文件执行对照")
    check.add_argument("problem", type=Path, help="题面 JSON 文件路径")
    check.add_argument(
        "--json", action="store_true", help="输出机器可读 JSON 报告"
    )
    check.add_argument(
        "--no-constraints",
        action="store_true",
        help="不应用唯一约束过滤（枚举全部重数向量）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check":
        domain, q1, q2 = load_problem(args.problem)
        report = check_equivalence(
            domain, q1, q2, enforce_constraints=not args.no_constraints
        )
        if args.json:
            print(report.to_json())
        else:
            print(report.describe())
        return 0 if report.equivalent else 1
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
