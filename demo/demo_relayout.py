"""合成数据端到端演示：隔离核驱逐 + 抢占链 + 预留归属 + 无法安置容器。

运行方式（工作区根目录）：
    python3 -I demo/demo_relayout.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from numa_relayout import (  # noqa: E402
    Container,
    Core,
    NodeConfig,
    relayout,
    verify_plan,
)


def show(title: str, config: NodeConfig) -> None:
    print("=" * 72)
    print(title)
    print("-" * 72)
    print("核布局 (核: 线程对, 预留归属):")
    for core in config.cores:
        owner = core.reservation or "公共池"
        print(f"  核{core.core_id} 线程{sorted(core.threads)} 归属={owner}")
    print("容器绑定:")
    for c in config.containers:
        print(
            f"  {c.container_id} 单元={c.unit} 绑定核={c.bound_core} "
            f"最大暂停步={c.max_pause_steps}"
        )
    print(f"隔离核: {sorted(config.isolated_cores)}")

    plan = relayout(config)
    print("\n逐步变更:")
    if not plan.steps:
        print("  （无步骤：原位保留或无可行搬迁）")
    for step in plan.steps:
        print(
            f"  #{step.step_index} {step.kind.value:6s} "
            f"{step.container_id} cpuset={sorted(step.cpuset)}"
            + (
                f"  取得核{step.acquired_core}/释放核{step.released_core}"
                if step.kind.value == "switch"
                else ""
            )
        )
    print("终态绑定:", dict(plan.final_bindings))
    print("终态占用:", dict(plan.final_occupancy))
    if plan.unplaceable:
        print("无法安置:")
        for u in plan.unplaceable:
            print(f"  {u.container_id}: {u.reason.value} — {u.detail}")
    violations = verify_plan(config, plan)
    print("独立校验:", "全部检查点合规" if not violations else violations)
    print()


def main() -> None:
    # 场景 1：抢占链。核0 隔离，c1 抢占 c2 的核1，c2 先搬到空闲核2。
    show(
        "场景1：隔离驱逐触发两级抢占链（先取得后释放，受害者先动）",
        NodeConfig(
            cores=[Core(i, 2 * i, 2 * i + 1) for i in range(3)],
            containers=[
                Container("c1", "uA", bound_core=0, max_pause_steps=5),
                Container("c2", "uA", bound_core=1, max_pause_steps=5),
            ],
            isolated_cores=frozenset({0}),
        ),
    )

    # 场景 2：预留归属。uA 容器不能使用 uB 预留核，只能用公共核。
    show(
        "场景2：跨单元预留保护（uA 容器不得落到 uB 预留核）",
        NodeConfig(
            cores=[
                Core(0, 0, 1, reservation=None),
                Core(1, 2, 3, reservation="uB"),
                Core(2, 4, 5, reservation=None),
            ],
            containers=[
                Container("c1", "uA", bound_core=0, max_pause_steps=5),
                Container("c2", "uB", bound_core=1, max_pause_steps=5),
            ],
            isolated_cores=frozenset({0}),
        ),
    )

    # 场景 3：容量够但完整兄弟核对凑不齐。
    show(
        "场景3：线程容量够，但合规完整兄弟核对被冻结容器整核占住",
        NodeConfig(
            cores=[
                Core(0, 0, 1, reservation=None),
                Core(1, 2, 3, reservation=None),
                Core(2, 4, 5, reservation="uB"),
            ],
            containers=[
                Container("c1", "uA", bound_core=0, max_pause_steps=9),
                # 预算 0 -> 不可暂停、不可抢占，整核占住唯一合规目的核
                Container("c2", "uA", bound_core=1, max_pause_steps=0),
                Container("c3", "uB", bound_core=2, max_pause_steps=9),
            ],
            isolated_cores=frozenset({0}),
        ),
    )


if __name__ == "__main__":
    main()
