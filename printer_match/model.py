"""领域数据模型。

坐标约定（纸面方向）：

* ``PrintEvent.steps`` 是该打点行相对会话起点的走纸电机**累计**步数（带
  符号）。正常进纸使累计步数单调增加；一次“进纸后回退”会让后续打点的
  累计步数减小，重新压到先前的纸面上（叠印）。
* 纸上物理位置 ``position = steps * d``，``d`` 是整张纸共用的每步位移，
  且必须落在调查员给定的区间 ``[d_min, d_max]`` 内。
* 两个标记行在纸面上的有向距离（小票上的后一个标记减前一个标记）等于
  对应两个打点位置之差，即 ``distance = (steps_b - steps_a) * d``。
* 标记按小票从上到下排列，因此它们对应的累计步数必须严格递增；但打点
  行号（打印时的发生顺序）在回退处可以不单调。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PrintEvent:
    """一次打点记录。

    Attributes:
        line: 打印会话内的打点行号，必须为正整数，且在会话内唯一递增
            （它表示打印发生的先后顺序）。
        steps: 该打点相对会话起点的走纸电机累计步数，带符号。回退时
            可以出现非单调甚至负值的累计步数。
    """

    line: int
    steps: int

    def __post_init__(self) -> None:
        if not isinstance(self.line, int) or isinstance(self.line, bool):
            raise TypeError("line 必须是整数")
        if not isinstance(self.steps, int) or isinstance(self.steps, bool):
            raise TypeError("steps 必须是整数")
        if self.line <= 0:
            raise ValueError("line 必须为正整数")


@dataclass(frozen=True)
class PrintSession:
    """一台打印机的一次打印会话（保全包中的一条记录）。"""

    session_id: str
    events: tuple[PrintEvent, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id:
            raise ValueError("session_id 必须是非空字符串")
        if not self.events:
            raise ValueError(f"会话 {self.session_id!r} 至少要有一个打点事件")
        seen: set[int] = set()
        previous_line = 0
        for event in self.events:
            if not isinstance(event, PrintEvent):
                raise TypeError("events 中的元素必须是 PrintEvent")
            if event.line in seen:
                raise ValueError(
                    f"会话 {self.session_id!r} 中行号 {event.line} 重复"
                )
            if event.line <= previous_line:
                raise ValueError(
                    f"会话 {self.session_id!r} 的行号必须严格递增"
                )
            seen.add(event.line)
            previous_line = event.line

    @property
    def line_to_steps(self) -> dict[int, int]:
        """行号到累计步数的映射，便于复核时直接查表。"""
        return {event.line: event.steps for event in self.events}

    def has_backfeed(self) -> bool:
        """判断会话自身是否包含回退（相邻事件累计步数下降）。"""
        return any(
            later.steps < earlier.steps
            for earlier, later in zip(self.events, self.events[1:])
        )


@dataclass(frozen=True)
class Marker:
    """残缺小票上一个已辨认的标记行。"""

    marker_id: str
    required: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.marker_id, str) or not self.marker_id:
            raise ValueError("marker_id 必须是非空字符串")
        if not isinstance(self.required, bool):
            raise TypeError("required 必须是布尔值")


@dataclass(frozen=True)
class DistanceConstraint:
    """两个标记行之间的纸面距离约束。

    ``left``/``right`` 是按小票从上到下的标记下标（从 0 开始），
    必须满足 ``left < right``；``distance`` 为正，表示右标记相对左标记
    在纸面上向下的距离。
    """

    left: int
    right: int
    distance: float

    def __post_init__(self) -> None:
        if not isinstance(self.left, int) or isinstance(self.left, bool):
            raise TypeError("约束下标必须是整数")
        if not isinstance(self.right, int) or isinstance(self.right, bool):
            raise TypeError("约束下标必须是整数")
        if self.left < 0 or self.right < 0:
            raise ValueError("约束下标不能为负")
        if self.left >= self.right:
            raise ValueError("约束必须满足 left < right（标记自上而下）")
        if not isinstance(self.distance, (int, float)) or isinstance(
            self.distance, bool
        ):
            raise TypeError("distance 必须是数值")
        if self.distance <= 0:
            raise ValueError("标记间纸面距离必须为正")


@dataclass(frozen=True)
class ReceiptEvidence:
    """残缺小票证据：标记顺序、标记间距与每步位移区间。"""

    markers: tuple[Marker, ...]
    constraints: tuple[DistanceConstraint, ...]
    step_min: float
    step_max: float

    def __post_init__(self) -> None:
        if not self.markers:
            raise ValueError("至少要有一个标记")
        if len({m.marker_id for m in self.markers}) != len(self.markers):
            raise ValueError("marker_id 不能重复")
        if not isinstance(self.step_min, (int, float)) or isinstance(
            self.step_min, bool
        ):
            raise TypeError("step_min 必须是数值")
        if not isinstance(self.step_max, (int, float)) or isinstance(
            self.step_max, bool
        ):
            raise TypeError("step_max 必须是数值")
        if self.step_min <= 0:
            raise ValueError("每步位移下限必须为正")
        if self.step_min > self.step_max:
            raise ValueError("step_min 不能大于 step_max")
        marker_count = len(self.markers)
        for constraint in self.constraints:
            if not isinstance(constraint, DistanceConstraint):
                raise TypeError("constraints 中的元素必须是 DistanceConstraint")
            if constraint.right >= marker_count:
                raise ValueError("约束下标超出标记范围")
        if not self.constraints:
            raise ValueError("至少需要一条标记间距约束，否则无法定位步距")

    @property
    def required_indices(self) -> tuple[int, ...]:
        return tuple(i for i, m in enumerate(self.markers) if m.required)
