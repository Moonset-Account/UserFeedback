"""``python3 -m broadcast_planner`` 运行一个本地合成演示（无外部依赖）。"""

from __future__ import annotations

import json

from .model import BroadcastProblem, TerminalSpec, VersionSpec
from .planner import diagnose, solve


def demo() -> None:
    versions = {
        "compact": VersionSpec(
            id="compact",
            header_len=16,
            slot_cost=32,
            tiers=(128, 256, 512),
            max_slots=8,
        ),
        "wide": VersionSpec(
            id="wide",
            header_len=48,
            slot_cost=8,
            tiers=(128, 256, 512),
            max_slots=16,
        ),
    }
    problem = BroadcastProblem(
        terminals=[
            TerminalSpec(1, ["compact", "wide"]),
            TerminalSpec(2, ["compact"]),
            TerminalSpec(3, ["wide"]),
            TerminalSpec(4, ["compact", "wide"]),
        ],
        versions=versions,
        conflict_pairs=[(1, 3), (2, 4)],
        max_packets=3,
    )
    result = solve(problem)
    print("=== 可安排场景 ===")
    print(json.dumps(result.plan.to_dict() if result.ok else result.diagnosis.to_dict(),
                     ensure_ascii=False, indent=2))

    bad = BroadcastProblem(
        terminals=[TerminalSpec(i, ["v1"]) for i in range(1, 5)],
        versions={"v1": VersionSpec("v1", 8, 16, (64, 128, 256), 8)},
        conflict_pairs=[(1, 2), (1, 3), (2, 3)],  # 1/2/3 两两冲突
        max_packets=2,
    )
    print("\n=== 包数上限不足场景 ===")
    diagnosis = diagnose(bad)
    print(diagnosis.message)
    print(json.dumps(diagnosis.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    demo()
