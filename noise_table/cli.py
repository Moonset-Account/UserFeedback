"""命令行入口：读取 JSON 规格，构造并（可选）验收，输出 JSON 结果。

示例::

    python3 -m noise_table --spec-json '{"counts":[1,6],"max_depth":3,"tolerances":"0"}'
    python3 -m noise_table --spec-file spec.json --exact --simulate --samples 50000
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from .accept import accept_plan
from .optimize import build_plan, exact_optimize, heuristic_optimize
from .spec import InfeasibleSpecError, Spec


def _load_spec(args: argparse.Namespace) -> Spec:
    if args.spec_json is not None:
        data = json.loads(args.spec_json)
    elif args.spec_file is not None:
        with open(args.spec_file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        raise SystemExit("必须提供 --spec-json 或 --spec-file")
    return Spec.from_dict(data)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="noise_table",
        description="构造公平随机位驱动的离散噪声二叉决策树（支持重试叶与精确成本）",
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--spec-json", help="JSON 规格字符串")
    src.add_argument("--spec-file", help="JSON 规格文件路径")
    parser.add_argument("--exact", action="store_true", help="强制小深度精确 DP 最优")
    parser.add_argument("--greedy", action="store_true", help="强制启发式构造")
    parser.add_argument("--simulate", action="store_true", help="附加确定性合成仿真验收")
    parser.add_argument("--samples", type=int, default=100_000, help="仿真产出样本数")
    parser.add_argument("--seed", type=int, default=20261208, help="仿真随机种子")
    parser.add_argument("--report", action="store_true", help="在 JSON 后额外打印可读验收报告")
    args = parser.parse_args(argv)

    spec = _load_spec(args)
    try:
        if args.exact:
            result = exact_optimize(spec)
            if not result.feasible or result.plan is None:
                print(json.dumps({"feasible": False, "certificate": result.certificate},
                                 ensure_ascii=False, indent=2, default=str))
                return 2
            plan = result.plan
        elif args.greedy:
            result = heuristic_optimize(spec)
            if not result.feasible or result.plan is None:
                print(json.dumps({"feasible": False, "certificate": result.certificate},
                                 ensure_ascii=False, indent=2, default=str))
                return 2
            plan = result.plan
        else:
            plan = build_plan(spec)
    except InfeasibleSpecError as exc:
        print(json.dumps({"feasible": False, "error": str(exc),
                          "diagnostics": exc.diagnostics},
                         ensure_ascii=False, indent=2, default=str),
              file=sys.stderr)
        return 2

    report = accept_plan(plan, simulate=args.simulate, samples=args.samples, seed=args.seed)
    payload: dict[str, Any] = plan.to_dict()
    payload["acceptance_report"] = report.to_dict()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.report:
        print("\n" + report.summary(), file=sys.stderr)
    return 0 if report.accepted else 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
