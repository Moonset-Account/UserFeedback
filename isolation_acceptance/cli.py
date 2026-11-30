"""命令行入口：离线读取变更单 JSON 并输出验收结论。

用法::

    python3 -m isolation_acceptance.cli <plan.json> [--state-cap N] [--phases]

全程离线，不发起任何网络请求，也不安装第三方依赖。
退出码：0 = 全部满足；1 = 发现异常序列；2 = 输入计划不合法；3 = 未穷举（触顶）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

# 支持以脚本方式直接运行（含 python -I）：把工作区根注入 sys.path。
_WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
if str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(_WORKSPACE_ROOT))

from isolation_acceptance.engine import DEFAULT_STATE_CAP, explain_sequence, verify_plan
from isolation_acceptance.errors import PlanError
from isolation_acceptance.model import parse_plan


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="isolation_acceptance",
        description="内部维护网隔离变更离线验收器（穷举合法并发顺序与单步失败回退路径）",
    )
    parser.add_argument("plan", help="变更单 JSON 文件路径")
    parser.add_argument(
        "--state-cap",
        type=int,
        default=DEFAULT_STATE_CAP,
        help=f"单场景 BFS 状态数上限（默认 {DEFAULT_STATE_CAP}），超过则该场景标记为未穷举",
    )
    parser.add_argument(
        "--phases",
        action="store_true",
        help="附加输出异常序列（或成功代表路径）的分阶段重放明细",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        with open(args.plan, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        plan = parse_plan(data)
    except (OSError, json.JSONDecodeError, PlanError) as exc:
        print(f"输入计划不合法: {exc}", file=sys.stderr)
        return 2

    result = verify_plan(plan, state_cap=args.state_cap)
    payload = result.to_dict()

    if args.phases:
        if result.anomaly is not None and result.anomaly.sequence:
            payload["phase_replay"] = explain_sequence(plan, result.anomaly.sequence)
        else:
            success = next((s for s in result.scenarios if s.scenario == "success"), None)
            if success is not None and success.representative_path:
                payload["phase_replay"] = explain_sequence(
                    plan, success.representative_path
                )

    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")

    if result.status == "satisfied":
        return 0
    if result.status == "anomaly":
        return 1
    return 3


if __name__ == "__main__":
    raise SystemExit(main())


# ---------------------------------------------------------------------- #
# 人类可读摘要（供测试与人工核查复用）
# ---------------------------------------------------------------------- #
def format_text_report(result, plan) -> str:
    """生成中文纯文本验收报告。"""

    lines: List[str] = []
    lines.append(f"验收结论: {result.status}")
    lines.append(
        f"变更步骤数: {result.plan_step_count}，场景数: {len(result.scenarios)}，"
        f"穷举状态数: {result.total_states}，约束检查次数: {result.total_checks}"
    )
    if result.initial_violations:
        lines.append("初始状态已违反约束:")
        for constraint in result.initial_violations:
            lines.append(f"  - {constraint.describe()}")
    if result.anomaly is not None:
        anomaly = result.anomaly
        lines.append(
            f"最短异常序列（场景 {anomaly.scenario}，{len(anomaly.sequence)} 个事件）:"
        )
        for eid in anomaly.sequence:
            lines.append(f"  * {eid}")
        lines.append("受影响约束:")
        for constraint in anomaly.violations:
            lines.append(f"  - {constraint.describe()}")
    else:
        lines.append("各阶段（所有合法完成顺序与单步失败回退路径）均满足全部约束。")
    for scenario in result.scenarios:
        lines.append(
            f"  场景 {scenario.scenario}: {scenario.status} "
            f"(状态 {scenario.states_explored}, 检查 {scenario.checks})"
        )
    return "\n".join(lines)
