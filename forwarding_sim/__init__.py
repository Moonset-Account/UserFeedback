"""多链路仿真转发模块。

公开 API 概览（详见 README.md）：

模型
----
- :class:`LinkSpec`        可选链路：每拍容量、延迟上下界、初始排队。
- :class:`Packet`          按流的输入包：流号、包序号、发包时刻。
- :class:`DrainReceipt`    排空回执：声明某链路上某个流在某时刻已排空。
- :class:`ScheduledPacket` 已安排发送的包及其发送时刻、接收区间。
- :class:`BlockedPacket`   被挂起/无法安排的包及原因。
- :class:`SimResult`       一次仿真的结果。

调度
----
- :class:`ForwardingScheduler`  多链路转发仿真器。
- :func:`least_loaded_selector` 默认链路选择器（最空闲，平局取 id 小者）。
- :data:`POLICY_STAY` / :data:`POLICY_WAIT`  换链策略。

重放与校验
----------
- :func:`receive_windows`          逐包重放接收区间。
- :func:`flow_trajectory`          提取单条流的轨迹。
- :func:`validate_schedule`        独立复核容量、同拍顺序与跨链顺序约束。
"""

from .models import (
    BlockedPacket,
    DrainReceipt,
    LinkSpec,
    Packet,
    ScheduledPacket,
    SimResult,
)
from .scheduler import (
    DECISION_AFTER_RECEIPT,
    DECISION_INITIAL,
    DECISION_STAY,
    DECISION_SWITCH,
    ForwardingScheduler,
    POLICY_STAY,
    POLICY_WAIT,
    SelectorContext,
    least_loaded_selector,
)
from .replay import (
    ReceiveWindow,
    flow_trajectory,
    receive_windows,
    validate_schedule,
)

__all__ = [
    "BlockedPacket",
    "DrainReceipt",
    "LinkSpec",
    "Packet",
    "ScheduledPacket",
    "SimResult",
    "DECISION_AFTER_RECEIPT",
    "DECISION_INITIAL",
    "DECISION_STAY",
    "DECISION_SWITCH",
    "ForwardingScheduler",
    "POLICY_STAY",
    "POLICY_WAIT",
    "SelectorContext",
    "least_loaded_selector",
    "ReceiveWindow",
    "flow_trajectory",
    "receive_windows",
    "validate_schedule",
]
