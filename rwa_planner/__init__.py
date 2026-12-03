"""rwa_planner：小型光网专线波长规划库。

公开 API：
  Network / Converter / Request   数据模型
  plan(network, requests)         规划（最大化总优先权，再最小化转换槽数）
  PlanResult / Lightpath          规划结果与逐跳波长方案
  replay(network, requests, assignment) / ReplayReport   独立回放校验
  NO_FEASIBLE_PATH / RESOURCE_CONTENTION                 拒绝原因代码
  NetworkError                    输入数据不合法
"""
from .model import (
    Converter,
    Lightpath,
    Network,
    NetworkError,
    PlanResult,
    Request,
)
from .replay import ReplayReport, replay
from .solver import NO_FEASIBLE_PATH, RESOURCE_CONTENTION, plan

__all__ = [
    "Converter",
    "Lightpath",
    "Network",
    "NetworkError",
    "PlanResult",
    "Request",
    "ReplayReport",
    "replay",
    "plan",
    "NO_FEASIBLE_PATH",
    "RESOURCE_CONTENTION",
]
