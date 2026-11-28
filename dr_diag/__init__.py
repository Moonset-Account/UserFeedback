"""离线灾备诊断决策模块。

输入候选故障组合、只读检查在各组合下的结果、耗时、可并行关系与
前置解锁条件，输出使最坏区分耗时最短的检查决策树。

公开入口见 :mod:`dr_diag.planner`、:mod:`dr_diag.replay` 与
:mod:`dr_diag.examples`。
"""

from .model import Check, Problem, Result, make_problem
from .planner import DecisionNode, plan
from .replay import ReplayError, list_branches, narrow_candidates, replay
from .examples import build_cheapest_trap, build_interleaved_services

__all__ = [
    "Check",
    "Problem",
    "Result",
    "make_problem",
    "DecisionNode",
    "plan",
    "ReplayError",
    "list_branches",
    "narrow_candidates",
    "replay",
    "build_cheapest_trap",
    "build_interleaved_services",
]
