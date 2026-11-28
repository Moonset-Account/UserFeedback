"""命令行演示：打印三个内置合成问题的决策树与分支。

用法::

    python3 -m dr_diag.demo
"""

from __future__ import annotations

from .examples import (
    build_cheapest_trap,
    build_interleaved_services,
    build_locked_ambiguity,
)
from .planner import DecisionNode, plan
from .replay import list_branches


def _render(node: DecisionNode, indent: int = 0) -> str:
    pad = "  " * indent
    if node.is_leaf:
        extra = (
            f" 共存歧义={list(node.ambiguous_candidates)}"
            if node.status == "ambiguous"
            else ""
        )
        return f"{pad}[{node.status}] 剩余候选={list(node.candidates)}{extra}\n"
    text = (
        f"{pad}批次={list(node.step.batch)} "
        f"并行={node.step.is_parallel} "
        f"耗时={node.step.duration} "
        f"最坏剩余={node.worst_remaining_cost}\n"
    )
    for key, child in node.children.items():
        obs = ", ".join(f"{o.check_id}={o.result.value}" for o in key)
        text += f"{pad}  观测({obs}) =>\n"
        text += _render(child, indent + 2)
    return text


def main() -> None:
    for title, builder in [
        ("最便宜检查反增最坏耗时", build_cheapest_trap),
        ("并行/前置解锁/未知交错", build_interleaved_services),
        ("解锁后仍共存歧义", build_locked_ambiguity),
    ]:
        root = plan(builder())
        print(f"=== {title} ===")
        print(_render(root), end="")
        for branch in list_branches(root):
            path = " -> ".join(
                f"{obs.check_id}:{obs.result.value}" for obs in branch.observations
            )
            print(
                f"  分支[{branch.status}] 累计耗时={branch.cumulative_cost} "
                f"剩余={list(branch.remaining_candidates)} | {path}"
            )
        print()


if __name__ == "__main__":
    main()
