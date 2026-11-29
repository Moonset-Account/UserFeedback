"""周期授权规划：多个光终端共享一根上行光纤的发射窗口调度。

公共入口：
    plan(scenario)            规划中心接收时间表与各终端本地发射时间表
    replay(scenario, schedule) 对既有时间表做边界回放检查
"""

from .model import Frame, Gear, Scenario, Terminal
from .output import Burst, FrameWindow, Schedule
from .planner import plan
from .replay import ReplayReport, replay
from .formatting import render_schedule

__all__ = [
    "Frame",
    "Gear",
    "Scenario",
    "Terminal",
    "Burst",
    "FrameWindow",
    "Schedule",
    "plan",
    "replay",
    "ReplayReport",
    "render_schedule",
]
