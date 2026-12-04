"""周期性功能单元的模数调度（software pipelining / modulo scheduling）。

公开 API：
    Reservation, Operation, Dependence, Problem
    ScheduleResult, PlaybackReport, PlaybackStep
    solve, build_playback, lower_bounds, verify_schedule
"""

from .model import Dependence, Operation, Problem, Reservation
from .scheduler import PlaybackReport, PlaybackStep, ScheduleResult, build_playback, lower_bounds, solve, verify_schedule

__all__ = [
    "Reservation",
    "Operation",
    "Dependence",
    "Problem",
    "ScheduleResult",
    "PlaybackReport",
    "PlaybackStep",
    "solve",
    "build_playback",
    "lower_bounds",
    "verify_schedule",
]
