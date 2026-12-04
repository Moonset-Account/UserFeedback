#!/usr/bin/env python3
"""本地合成数据演示：运行内置 6 个场景并打印中文验收报告。

用法（在工作区根目录）::

    python3 examples/demo.py

仅使用标准库与本仓库的 custody_acceptance 包，不联网、不安装依赖。
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from custody_acceptance.synthetic import all_scenarios  # noqa: E402


def main() -> int:
    for scenario in all_scenarios():
        report = scenario.run()
        print("\n" + report.render_text(max_detail=3))
        # 演示脚本自带的轻量断言：场景声明的预期必须与实际一致
        if scenario.expected_match is not None:
            assert report.matches == scenario.expected_match, (
                scenario.name, report.matches, scenario.expected_match
            )
        if scenario.expected_min_size is not None:
            assert report.minimum_discrepancy_size == scenario.expected_min_size, (
                scenario.name, report.minimum_discrepancy_size,
                scenario.expected_min_size,
            )
        print(f"[demo 自检通过] {scenario.name}")
    print("\n全部合成场景演示完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
