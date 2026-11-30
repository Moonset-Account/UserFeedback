#!/usr/bin/env python3
"""题面两个回放场景的可执行演示。

运行：``python3 demo.py``（无需安装任何依赖，仅用标准库）。

每个场景都连续执行两次并比对 :meth:`ExecutionResult.replay_signature`，
用实测证据证明可重放；随后打印最终表内容与带父子关系的执行记录。
"""

from __future__ import annotations

from trigger_engine import Engine, Policy, render_report
from trigger_engine.scenarios import (
    build_nested_failure_scenario,
    build_row_failure_scenario,
)


def _replay_twice(label: str, builder) -> None:
    engine = Engine()
    first = engine.run(builder())
    second = Engine().run(builder())
    sig1 = first.replay_signature()
    sig2 = second.replay_signature()
    assert sig1 == sig2, f"{label} 两次重放签名不一致"
    print(render_report(first, title=label))
    print(f"\n[重放校验] 两次执行签名一致：{sig1 == sig2}")
    print("\n" + "=" * 78 + "\n")


def main() -> None:
    # 场景一：多行语句第二行 ROW 失败
    _replay_twice(
        "回放一：第二行规则失败（ROW 策略，丢弃当前行连同派生写）",
        build_row_failure_scenario,
    )

    # 场景二：嵌套语句失败，分别以 ROW / STATEMENT 回放
    for policy in (Policy.ROW, Policy.STATEMENT):
        _replay_twice(
            f"回放二：嵌套语句失败（{policy.name} 策略）",
            lambda p=policy: build_nested_failure_scenario(p),
        )


if __name__ == "__main__":
    main()
