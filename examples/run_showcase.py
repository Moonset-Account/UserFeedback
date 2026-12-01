#!/usr/bin/env python3
"""Run the canonical "cheaper foresight plan but no side can be chosen in
advance" worked example and print the full action tree / bills / SOC / gap
check.  Usage:  python3 examples/run_showcase.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from demand_scheduler import run_showcase  # noqa: E402

if __name__ == "__main__":
    sol = run_showcase(print_report=True)
    check = sol.showcase_check
    assert check["all_scenarios_have_cheaper_clairvoyant"], check
    assert check["conflict_exists"], check
    print("\n[PASS] 每条情景的预知计划都更便宜，且共同前缀冲突存在；"
          "盲目选边在另一情景下不可行或更贵。")
