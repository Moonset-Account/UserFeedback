"""封闭采集网协议验收器（仅使用合成输入，本地离线运行）。

公开 API：
  * 模型：Transition、FSM、as_fraction
  * 观察：SILENCE、Packet、visible_distribution、build_segment
  * 验收：compare_machines、accept_protocol、ComparisonResult、
    DistinguishingPrefix、prefix_marginal、format_word、format_symbol
"""

from .compare import (
    ComparisonResult,
    DistinguishingPrefix,
    accept_protocol,
    compare_machines,
    format_symbol,
    format_word,
    prefix_marginal,
)
from .model import FSM, Transition, as_fraction
from .observation import (
    Packet,
    SILENCE,
    build_segment,
    visible_distribution,
)

__all__ = [
    "Transition",
    "FSM",
    "as_fraction",
    "SILENCE",
    "Packet",
    "build_segment",
    "visible_distribution",
    "DistinguishingPrefix",
    "ComparisonResult",
    "prefix_marginal",
    "compare_machines",
    "accept_protocol",
    "format_symbol",
    "format_word",
]
