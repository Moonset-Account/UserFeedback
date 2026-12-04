"""命令行入口：``python -m interleave_scheduler <problem.json> [--json]``。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .io import load_problem, problem_from_dict, result_to_dict
from .report import render_report
from .solve import solve_problem


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="interleave_scheduler",
        description=(
            "交织排程库：为最多 14 个符号求满足全部擦除窗口组、"
            "可恢复的最短交织日程，并打印逐码字最坏擦除与对应窗口。"
        ),
    )
    parser.add_argument(
        "problem",
        help="题目 JSON 文件路径；传入 - 表示从标准输入读取 JSON",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 输出结构化求解结果（默认输出中文文本报告）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        if args.problem == "-":
            data = json.load(sys.stdin)
            problem = problem_from_dict(data)
        else:
            problem = load_problem(Path(args.problem))
        result = solve_problem(problem)
    except (OSError, ValueError, KeyError) as exc:
        print(f"输入/求解失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if args.json:
        json.dump(result_to_dict(result), sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_report(result) + "\n")

    return 0 if result.feasible else 2


if __name__ == "__main__":
    raise SystemExit(main())
