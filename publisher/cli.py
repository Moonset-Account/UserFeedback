"""命令行入口。

用法::

    python3 -m publisher --demo                 # 运行内置合成场景演示（人类可读）
    python3 -m publisher problem.json          # 求解 JSON 问题，结果输出 JSON
    python3 -m publisher problem.json -o out.json

JSON 结果中 ``broadcast`` 是给访客的播报，``auditor_only`` 是仅供审核员
核对的候选起点集合，二者分键输出。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .serialization import dump_solution, load_problem, solution_to_dict
from .solver import publish, verify_solution
from .demo import run_demo


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m publisher",
        description="楼内无障碍方位发布器：k-匿名扇区播报与最低代价联合方案求解。",
    )
    parser.add_argument("problem", nargs="?", help="问题 JSON 文件路径")
    parser.add_argument("--demo", action="store_true", help="运行内置本地合成演示")
    parser.add_argument("-o", "--output", help="把 JSON 结果写入指定文件")
    parser.add_argument("--no-verify", action="store_true", help="跳过发布串独立复核")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.demo:
        return run_demo()

    if not args.problem:
        print("错误：请提供问题 JSON 路径，或使用 --demo 运行合成演示。", file=sys.stderr)
        build_parser().print_help(sys.stderr)
        return 2

    problem = load_problem(Path(args.problem))
    solution = publish(problem)
    if not args.no_verify and solution.feasible:
        if not verify_solution(problem, solution):
            print("错误：发布串独立复核未通过。", file=sys.stderr)
            return 3

    payload = solution_to_dict(solution)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        dump_solution(solution, Path(args.output))
        print(f"结果已写入 {args.output}")
    else:
        print(text)
    return 0 if solution.feasible else 1


if __name__ == "__main__":
    raise SystemExit(main())
