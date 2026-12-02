"""eink_clear —— 电子纸涉密阅览终端的清屏策略模块。

题面形式化
==========

屏幕由至多三个电极组构成，每组至多六个余电状态。每个状态有一个颜色读数
（例如 ``白`` / ``黑``），并配有：

* 擦屏指令转移表：擦屏期间关显示，所有组接收**同一串**擦屏指令，指令带
  正整数耗时；
* 公开翻页键转移表：交接后使用者可任意连续按公开键，键序列不可预知。

输入给出若干种可能的整屏初态（每个整屏初态是各组状态的一个元组）。
模块提供三类能力：

1. :func:`eink_clear.find_clearance` —— 求总耗时最短的擦屏序列，使序列结束后
   每组对所有可能初态都满足：颜色为指定白色，且各候选余电状态在公开键
   自动机上颜色行为等价（因而此后任意按键序列下逐组颜色都与原初态无关）。
   有限状态空间内穷尽搜索，无解时返回 ``ok=False``。
2. :func:`eink_clear.evaluate_sequence` / :func:`eink_clear.is_safe_sequence` ——
   独立复核一串给定擦屏动作是否满足交接安全条件。
3. :func:`eink_clear.diagnose` —— 对一串**已经采用**的擦屏动作，若交接后
   仍能区分两种列出的初态，返回这两种初态与最短公开按键序列。

仅依赖 Python 标准库，Python 3.11。
"""

from .model import (
    EraseCommand,
    GroupSpec,
    PanelProblem,
    SpecError,
    parse_action_sequence,
    problem_from_dict,
)
from .automata import color_trace, equivalence_map, shortest_key_word
from .planner import (
    ClearanceResult,
    SafetyReport,
    evaluate_sequence,
    find_clearance,
    is_safe_sequence,
)
from .diagnose import Distinction, diagnose, distinguish_initial_pair
from .scenarios import acceptance_dict, acceptance_problem

__version__ = "1.0.0"

__all__ = [
    # 数据模型 / 输入
    "EraseCommand",
    "GroupSpec",
    "PanelProblem",
    "SpecError",
    "problem_from_dict",
    "parse_action_sequence",
    # 规划与复核
    "ClearanceResult",
    "SafetyReport",
    "find_clearance",
    "evaluate_sequence",
    "is_safe_sequence",
    # 诊断
    "Distinction",
    "diagnose",
    "distinguish_initial_pair",
    # 自动机工具
    "equivalence_map",
    "shortest_key_word",
    "color_trace",
    # 题面验收场景
    "acceptance_problem",
    "acceptance_dict",
]
