"""仿真转发模块的数据模型。

时间以离散的整数“拍”(tick) 表示；所有字段经构造函数做基本合法性校验。
模型本身是不可变的（frozen dataclass），仿真过程中的可变状态由
:class:`~forwarding_sim.scheduler.ForwardingScheduler` 内部维护。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LinkSpec:
    """一条可选链路的静态规格。

    Attributes
    ----------
    link_id:
        链路标识。
    capacity_per_tick:
        每拍可安排发送的包数；链路容量按“已经安排的发送”计数。
    min_delay:
        单包传输延迟下界（含），实际延迟在 ``[min_delay, max_delay]`` 内取值。
    max_delay:
        单包传输延迟上界（含）。
    initial_queue:
        初始排队量：仿真开始前链路上已经安排、但尚未排空的包数。
        这些包占用前 ``initial_queue`` 个容量槽位（按每拍容量折算）。
    """

    link_id: str
    capacity_per_tick: int
    min_delay: int
    max_delay: int
    initial_queue: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.link_id, str) or not self.link_id:
            raise ValueError("link_id 必须是非空字符串")
        if self.capacity_per_tick <= 0:
            raise ValueError("capacity_per_tick 必须为正整数")
        if self.min_delay < 0 or self.max_delay < 0:
            raise ValueError("延迟不能为负")
        if self.min_delay > self.max_delay:
            raise ValueError("min_delay 不能大于 max_delay")
        if self.initial_queue < 0:
            raise ValueError("initial_queue 不能为负")


@dataclass(frozen=True)
class Packet:
    """一个输入包。

    Attributes
    ----------
    flow_id:
        流标识。
    seq:
        包在本流内的序号，非负且同一流内唯一。
    send_tick:
        发包时刻（拍）。
    """

    flow_id: str
    seq: int
    send_tick: int

    def __post_init__(self) -> None:
        if not isinstance(self.flow_id, str) or not self.flow_id:
            raise ValueError("flow_id 必须是非空字符串")
        if self.seq < 0:
            raise ValueError("包序号 seq 不能为负")
        if self.send_tick < 0:
            raise ValueError("send_tick 不能为负")


@dataclass(frozen=True)
class DrainReceipt:
    """链路排空回执。

    表示在 ``drain_tick`` 时刻收到通知：链路 ``link_id`` 上属于流
    ``flow_id`` 的包已经排空到水位 ``watermark_seq``（含该序号）。
    若同一条链路上该流已安排包的最大序号不超过水位，则该链路对本流
    不再有在途数据。
    """

    flow_id: str
    link_id: str
    watermark_seq: int
    drain_tick: int

    def __post_init__(self) -> None:
        if not isinstance(self.flow_id, str) or not self.flow_id:
            raise ValueError("flow_id 必须是非空字符串")
        if not isinstance(self.link_id, str) or not self.link_id:
            raise ValueError("link_id 必须是非空字符串")
        if self.watermark_seq < 0:
            raise ValueError("watermark_seq 不能为负")
        if self.drain_tick < 0:
            raise ValueError("drain_tick 不能为负")


@dataclass(frozen=True)
class ScheduledPacket:
    """一个已安排发送的包及其发送时刻与接收区间。"""

    flow_id: str
    seq: int
    send_tick: int
    """原始发包时刻。"""
    link_id: str
    departure_tick: int
    """实际安排发送（进入链路）的拍，含排队等待。"""
    earliest_arrival: int
    """最早到达时间 = departure_tick + 链路 min_delay。"""
    latest_arrival: int
    """最晚到达时间 = departure_tick + 链路 max_delay。"""
    decision: str
    """发送决策，见 scheduler.DECISION_* 常量。"""


@dataclass(frozen=True)
class BlockedPacket:
    """一个未能安排发送的包。"""

    flow_id: str
    seq: int
    send_tick: int
    reason: str
    """阻塞原因，见 scheduler.BLOCKED_* 常量。"""
    detail: str = ""


@dataclass
class SimResult:
    """一次仿真的结果。

    Attributes
    ----------
    scheduled:
        已安排发送的包，按 (flow_id, seq) 排序。
    blocked:
        未安排发送的包（如 wait 策略下始终等不到回执），按输入顺序排序。
    """

    scheduled: list[ScheduledPacket]
    blocked: list[BlockedPacket]

    def packet(self, flow_id: str, seq: int) -> ScheduledPacket | None:
        """按流号与序号取已安排的包，不存在返回 None。"""
        for sp in self.scheduled:
            if sp.flow_id == flow_id and sp.seq == seq:
                return sp
        return None

    def flow_packets(self, flow_id: str) -> list[ScheduledPacket]:
        """取某条流的全部已安排包（按序号排序）。"""
        return [sp for sp in self.scheduled if sp.flow_id == flow_id]
