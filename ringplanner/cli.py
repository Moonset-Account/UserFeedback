"""命令行入口：

* ``python3 -m ringplanner.cli demo``
    运行两个内置合成场景，规划并用合成明文复算，打印结果。
* ``python3 -m ringplanner.cli plan SPEC.json [--out PLAN.json]``
    读取规格 JSON，输出最优计划（默认打印 JSON 到 stdout）。

仅使用标准库；不发起任何网络请求。
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .executor import replay_plan
from .model import PlanSpecError, load_spec
from .planner import plan
from .scenarios import GROUP_PLAINTEXT, SHARING_PLAINTEXT, group_sum_spec, sharing_spec


def _print_demo() -> int:
    print("=" * 72)
    print("场景 1：group-sum-n8（正常分组求和，11 个候选）")
    print("=" * 72)
    spec1 = group_sum_spec()
    result1 = plan(spec1)
    if not result1.ok or result1.best is None:
        print("规划失败：", result1.reason)
        return 1
    p1 = result1.best
    print(f"枚举配置数={result1.configs_evaluated}，合法计划数={result1.configs_feasible}")
    print(f"最优轮换次数={p1.cost_rotations}，执行步骤数={len(p1.steps)}")
    for step in p1.sequence_dicts():
        extra = step.get("key") or (f"mask={step['mask']}" if step["op"] == "mask" else "")
        print(f"  {step['order']:>2}. {step['op']:<6} {step['id']:<12} "
              f"-> {step['target']:<8} refs={step['refs']} {extra}")
    replay1 = replay_plan(p1, GROUP_PLAINTEXT)
    print(f"合成明文={GROUP_PLAINTEXT}")
    print(f"复算 result[4]={replay1.env['result'][4]}（约定 10+20=30），"
          f"result[5]={replay1.env['result'][5]}（约定 30+40=70）")
    print(f"明文复算契约核对通过={replay1.ok}")

    print()
    print("=" * 72)
    print("场景 2：shared-alternatives-n4（共享中间项 + 可选实现 + 交错）")
    print("=" * 72)
    spec2 = sharing_spec()
    result2 = plan(spec2)
    if not result2.ok or result2.best is None:
        print("规划失败：", result2.reason)
        return 1
    p2 = result2.best
    print(f"枚举配置数={result2.configs_evaluated}，合法计划数={result2.configs_feasible}")
    print(f"最优轮换次数={p2.cost_rotations}，执行步骤数={len(p2.steps)}")
    for step in p2.sequence_dicts():
        extra = step.get("key") or (f"mask={step['mask']}" if step["op"] == "mask" else "")
        print(f"  {step['order']:>2}. {step['op']:<6} {step['id']:<12} "
              f"-> {step['target']:<8} refs={step['refs']} {extra}")
    replay2 = replay_plan(p2, SHARING_PLAINTEXT)
    print(f"合成明文={SHARING_PLAINTEXT}")
    print(f"复算 out_a[2]={replay2.env['out_a'][2]}（约定 100+200=300），"
          f"out_b[2]={replay2.env['out_b'][2]}（约定 100+300=400）")
    print(f"ra 被引用次数="
          f"{sum('ra' in s.refs for s in p2.steps)}，"
          f"ra 产生产生式次数="
          f"{sum(1 for s in p2.steps if s.target == 'ra')}")
    print(f"明文复算契约核对通过={replay2.ok}")
    if not (replay1.ok and replay2.ok):
        return 1
    print("CLI 内置场景演示全部通过（规划最优性 + 整数符号核对 + 合成明文复算）。")
    return 0


def _cmd_plan(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m ringplanner.cli plan")
    parser.add_argument("spec", help="规格 JSON 文件路径")
    parser.add_argument("--out", help="把计划 JSON 写入该文件（默认打印 stdout）")
    parser.add_argument(
        "--max-candidates", type=int, default=12,
        help="候选产生式上限（题面默认 12）",
    )
    args = parser.parse_args(argv)
    try:
        spec = load_spec(args.spec)
        result = plan(spec, max_candidate_items=args.max_candidates)
    except PlanSpecError as exc:
        print(f"规格错误: {exc}", file=sys.stderr)
        return 2
    if not result.ok or result.best is None:
        print(result.reason, file=sys.stderr)
        return 1
    payload = json.dumps(result.best.to_dict(), ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(payload + "\n")
        print(f"计划已写入 {args.out}（轮换次数={result.best.cost_rotations}）")
    else:
        print(payload)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("demo", "--demo"):
        return _print_demo()
    if argv[0] == "plan":
        return _cmd_plan(argv[1:])
    print("用法: python3 -m ringplanner.cli [demo | plan SPEC.json [--out FILE]]",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
