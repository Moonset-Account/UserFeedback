"""把内置合成场景的规划结果序列化为 examples/*.json，供 README 与人工复核。

运行：``python3 scripts/dump_examples.py``（仅使用标准库与本包）。
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from packing_planner.report import plan_to_dict  # noqa: E402
from packing_planner.solver import build_plan  # noqa: E402
from packing_planner.synthetic import (  # noqa: E402
    scenario_demo,
    scenario_infeasible_machines,
    scenario_multi_variant_disk,
)


def main() -> None:
    out_dir = os.path.join(ROOT, "examples")
    os.makedirs(out_dir, exist_ok=True)
    scenarios = {
        "demo_result.json": scenario_demo(),
        "multi_variant_result.json": scenario_multi_variant_disk(),
        "infeasible_result.json": scenario_infeasible_machines(),
    }
    for filename, instance in scenarios.items():
        result = build_plan(instance)
        path = os.path.join(out_dir, filename)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan_to_dict(result), fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        print(f"wrote {path} status={result.ok} bytes={result.plan.total_bytes if result.plan else None}")


if __name__ == "__main__":
    main()
