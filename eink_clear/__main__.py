"""命令行入口。

用法
----
* ``python3 -m eink_clear`` —— 运行题面验收场景并打印最优序列与诊断；
* ``python3 -m eink_clear examples/acceptance_spec.json`` —— 对自定义 dict
  规格求最优擦屏序列（JSON 输出）；
* 追加 ``--diagnose "快擦"`` 可对给定已采用动作串输出可区分初态与最短键序列。

仅使用标准库；不联网、不读取凭据。
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, is_dataclass
from typing import Any

from .diagnose import diagnose
from .model import parse_action_sequence, problem_from_dict
from .planner import evaluate_sequence, find_clearance
from .scenarios import acceptance_problem


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return {key: _jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    return value


def _print_acceptance_demo() -> int:
    problem = acceptance_problem()
    print("=" * 64)
    print("电子纸涉密阅览器清屏策略 —— 题面验收场景")
    print("=" * 64)
    print("面板状态:", problem.groups[0].states)
    print("颜色读数:", dict(problem.groups[0].colors))
    print("擦屏指令:", [(c.name, c.cost) for c in problem.commands])
    print("公开翻页键:", problem.page_keys)
    print("可能整屏初态:", problem.initial_states)
    print()

    result = find_clearance(problem)
    print("[1] 最短安全擦屏序列")
    print("    成功:", result.ok)
    print("    序列:", " -> ".join(result.actions) if result.actions else "(空序列)")
    print("    总耗时:", result.cost)
    print("    搜索节点: 弹出", result.explored_nodes, "/ 可达", result.reachable_nodes)
    print("    说明:", result.reason)
    report = evaluate_sequence(problem, result.actions)
    print("    独立复核 safe =", report.safe)
    print("    各初态交接后状态:", report.final_states)
    print()

    print("[2] 对已采用动作串 ['快擦'] 做交接后区分诊断")
    distinction = diagnose(problem, ("快擦",))
    if distinction is None:
        print("    两种初态不可区分。")
    else:
        print("    可区分初态 A:", distinction.initial_a)
        print("    可区分初态 B:", distinction.initial_b)
        print("    差异电极组:", distinction.group_name)
        print("    最短公开按键序列:", distinction.keys, "(按键", distinction.key_count, "次)")
        print("    A 颜色轨迹:", distinction.trace_a)
        print("    B 颜色轨迹:", distinction.trace_b)
    print()
    print("结论: 单次快擦(耗时1)后按一次翻页即暴露甲白/乙白差异；")
    print("      深刷(耗时3)一律转甲白且甲白翻页不变，故安全交接最低耗时为 3。")
    return 0


def _run_file(path: str, diagnose_text: str | None) -> int:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    problem = problem_from_dict(data)

    if diagnose_text is not None:
        actions = parse_action_sequence(diagnose_text, problem)
        distinction = diagnose(problem, actions)
        if distinction is None:
            payload = {"distinguishable": False, "actions": actions}
        else:
            payload = {"distinguishable": True, "distinction": _jsonable(distinction)}
    else:
        result = find_clearance(problem)
        payload = {"plan": _jsonable(result)}
        if result.ok:
            payload["verification"] = _jsonable(
                evaluate_sequence(problem, result.actions)
            )
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0 if (
        "plan" not in payload or payload["plan"]["ok"]
    ) else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        return _print_acceptance_demo()

    path = argv[0]
    diagnose_text = None
    if "--diagnose" in argv:
        index = argv.index("--diagnose")
        if index + 1 >= len(argv):
            print("错误: --diagnose 需要一个动作串参数", file=sys.stderr)
            return 2
        diagnose_text = argv[index + 1]
    return _run_file(path, diagnose_text)


if __name__ == "__main__":
    raise SystemExit(main())
