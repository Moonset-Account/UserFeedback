"""交织排程库 (interleaving scheduling library).

题目语义（见 README.md）：

* 若干纠错码字，每个码字有 ``symbols`` 个按原顺序发送的符号、一个最晚到齐
  时隙 ``deadline`` 和译码端可修复的擦除数 ``max_erasures``。
* 每个时隙 ``slot`` 有若干可用线路 ``availability[slot]``；一条线路在一个
  时隙最多承载一个符号，同一时隙的两条线路可以并发。
* ``ErasureWindow`` 是某条线路上一段连续时隙 [start, end]，落在其中的发送
  会被擦除。
* ``WindowGroup`` 是“一次可同时发生”的窗口集合；调度必须对**所有**窗口组
  都满足每个码字的擦除数不超过其修复能力。
* 目标：在总符号数 <= 14 的范围内，求最短日程（最小的最大占用时隙）；
  并列时按码字编号的字典序打破并列（先比交织码字序列，再比 (时隙, 线路)
  放置序列）。
* 报告逐码字的最坏擦除数及其对应的窗口组；同一符号被多个重合窗口覆盖时
  只计一次。

公开入口见 :func:`solve_problem` 与 :func:`render_report`。
"""

from .model import (
    MAX_TOTAL_SYMBOLS,
    Codeword,
    ErasureWindow,
    WindowGroup,
    Problem,
    Placement,
    Schedule,
    GroupHit,
    CodewordReport,
    Report,
    SolveResult,
    SchedulerError,
    ProblemError,
    NoFeasibleSchedule,
)
from .evaluate import evaluate_problem, erasure_counts_for_group
from .solve import (
    solve_problem,
    solve_problem_strict,
    iter_lex_words,
    assign_word,
    horizon_is_feasible,
    build_resources,
    schedule_tie_key,
)
from .report import render_report, format_report
from .io import load_problem, problem_from_dict, result_to_dict

__all__ = [
    "MAX_TOTAL_SYMBOLS",
    "Codeword",
    "ErasureWindow",
    "WindowGroup",
    "Problem",
    "Placement",
    "Schedule",
    "GroupHit",
    "CodewordReport",
    "Report",
    "SolveResult",
    "SchedulerError",
    "ProblemError",
    "NoFeasibleSchedule",
    "evaluate_problem",
    "erasure_counts_for_group",
    "solve_problem",
    "solve_problem_strict",
    "iter_lex_words",
    "assign_word",
    "horizon_is_feasible",
    "build_resources",
    "schedule_tie_key",
    "render_report",
    "format_report",
    "load_problem",
    "problem_from_dict",
    "result_to_dict",
]

__version__ = "1.0.0"
