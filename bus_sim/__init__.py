"""逐事件数字总线仿真内核。

公开 API：

值类型
------
- :class:`Value`：四值逻辑 ZERO / ONE / Z / X
- :func:`resolve` / :func:`resolve_bus`：多驱动总线裁决
- :class:`DelayMode`：TRANSPORT / INERTIAL

构件
----
- :class:`Source`：外部激励驱动
- :class:`Gate`：组合逻辑（NOT/BUF/AND/OR/NAND/NOR/XOR/XNOR）
- :class:`Wire`：带延迟模式的连线（传输 / 惯性）
- :class:`OscillationReport`：零时延振荡检测报告

内核
----
- :class:`Simulator`：事件驱动仿真器，含保存 / 恢复接口
- :class:`SimulatorError`

延迟语义（惯性延迟，VHDL 风格）
------------------------------
设传播延迟 d、抑制极限 r（0 <= r <= d，默认 r = d）：

1. 新边于 now 到达时，先撤销所有计划时刻 <= now 的本线待发边；
2. 再撤销区间 (now, now + d - r] 内与新值不同的待发边（与新值
   相同的边合并保留）；
3. 于 now + d 安排新值边。

r = 0 时退化为纯传输延迟（保留每个边沿）；r = d 时为默认纯惯性
延迟（窄于 d 的脉冲被吞掉）。
"""

from .values import Value, DelayMode, resolve, resolve_bus
from .components import Source, Gate, Wire, OscillationReport
from .simulator import Simulator, SimulatorError

__all__ = [
    "Value",
    "DelayMode",
    "resolve",
    "resolve_bus",
    "Source",
    "Gate",
    "Wire",
    "OscillationReport",
    "Simulator",
    "SimulatorError",
]
