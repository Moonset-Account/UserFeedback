"""本地合成数据演示：交错子群下的“逐步收窄 -> 候选锁定受保护者 -> 拒绝”。

运行：``python3 examples/demo.py``（仅使用本地合成数据与标准库）。
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from median_gate import DataRoom, Status  # noqa: E402


def main() -> int:
    domain = [0, 1, 2]  # 有限值域：低 / 中 / 高
    persons = ["a", "b", "c", "d"]
    groups = {
        "bc": ("b", "c"),        # 2 人组，较低中位数 = 两者较小值
        "cd": ("c", "d"),
        "abcd": ("a", "b", "c", "d"),  # 4 人组，较低中位数 = 排序后第 2 个
        "ab": ("a", "b"),
    }
    room = DataRoom(domain, persons, groups, protected=["a"])

    sequence = [
        ("bc", 0),     # 接受：a 不在该组，可能集仍是 {0,1,2}
        ("cd", 0),     # 接受：a 仍不受影响
        ("abcd", 1),   # 接受：a 的可能集收窄为 {1,2}，但仍有歧义
        ("ab", 2),     # 候选：min(a,b)=2 会把 a 锁定为 2 -> 拒绝
    ]

    for group, answer in sequence:
        decision = room.submit((group, answer))
        print(f"\n=== 提交候选 ({group}, {answer}) ===")
        print("结论:", decision.status.value, "| reason:", decision.reason_code)
        print("说明:", decision.message)
        print("发布前 a 的可能值:", list(decision.before_possible["a"]))
        if decision.after_possible is not None:
            print("发布后 a 的可能值:", list(decision.after_possible["a"]))
        if decision.before_assignments:
            print("发布前规范前两个可行赋值:")
            for world in decision.before_assignments:
                print("  ", world)
        for info in decision.locked:
            print(f"被锁定受保护者 {info.person!r}: "
                  f"{list(info.before_values)} -> {info.after_value!r}")
            print("  一对见证赋值:", info.witness_assignments)
        print("当前已答复历史:", room.answers)

    # 一个不自洽候选的单独演示：在现有三条历史上要求 abcd 的中位数为 2。
    bad = room.evaluate(("abcd", 2))
    print("\n=== 不自洽候选 (abcd, 2) ===")
    print("结论:", bad.status.value, "| reason:", bad.reason_code)
    print("说明:", bad.message)
    print("\nJSON 结果（最后一次拒绝决策）:")
    rejected = room.evaluate(("ab", 2))
    print(json.dumps(rejected.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
