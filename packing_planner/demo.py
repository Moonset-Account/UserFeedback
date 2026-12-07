"""可运行的演示：``python3 -m packing_planner.demo``。

使用 ``synthetic.scenario_demo`` 的本地合成实例，打印最优单盘内容与
每台机器的逐步空间账。
"""

from __future__ import annotations

from .report import render_plan
from .solver import build_plan
from .synthetic import scenario_demo


def main() -> int:
    instance = scenario_demo()
    result = build_plan(instance)
    print(render_plan(result))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
