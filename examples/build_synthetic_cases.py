#!/usr/bin/env python3
"""把 custody_acceptance.synthetic 中的六个标准场景导出为
``examples/synthetic_cases.json``（CLI 可用的用例数组）。

用法（工作区根目录）::

    python3 examples/build_synthetic_cases.py
    python3 -m custody_acceptance examples/synthetic_cases.json
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from custody_acceptance.synthetic import all_scenarios  # noqa: E402


def main() -> int:
    cases = []
    for sc in all_scenarios():
        cases.append(
            {
                "name": sc.name,
                "description": sc.description,
                "prime": sc.prime,
                "random_layout": sc.random_layout,
                "parties": sc.parties,
                "holders": sc.holders,
                "matrix": sc.matrix,
                "condition": sc.condition,
            }
        )
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "synthetic_cases.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cases, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"已写出 {len(cases)} 个用例 -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
