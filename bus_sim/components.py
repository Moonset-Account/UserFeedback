"""仿真构件：激励源、组合门、延迟连线与振荡报告。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple

from .gates import GATE_FUNCTIONS
from .values import DelayMode, Value


@dataclass
class Source:
    """外部激励驱动。

    :param name: 构件名，全局唯一。
    :param node: 驱动的目标节点名。
    :param waveform: 有序 ``(时刻, 值)`` 序列，时刻必须严格递增。
    :param initial: 首个波形边之前驱动保持的初始值。
    """

    name: str
    node: str
    waveform: Tuple[Tuple[int, Value], ...]
    initial: Value

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Source 名称必须是非空字符串")
        if not isinstance(self.node, str) or not self.node:
            raise ValueError("Source 目标节点名必须是非空字符串")
        previous = -1
        normalized: list[tuple[int, Value]] = []
        for time, value in self.waveform:
            time = int(time)
            if time < 0:
                raise ValueError("波形时刻不能为负")
            if time <= previous:
                raise ValueError("波形时刻必须严格递增")
            normalized.append((time, Value.coerce(value)))
            previous = time
        self.waveform = tuple(normalized)
        self.initial = Value.coerce(self.initial)


@dataclass
class Gate:
    """组合逻辑门，求值在微步（delta）内零时延传播。"""

    name: str
    kind: str
    inputs: Tuple[str, ...]
    output: str
    initial: Value
    func_name: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Gate 名称必须是非空字符串")
        self.kind = self.kind.upper()
        if self.kind not in GATE_FUNCTIONS:
            raise ValueError(
                f"不支持的门类型 {self.kind!r}，可选：{sorted(GATE_FUNCTIONS)}"
            )
        if not self.inputs:
            raise ValueError("门至少需要一个输入")
        if len(set(self.inputs)) != len(self.inputs):
            raise ValueError("门输入节点不能重复")
        if self.output in self.inputs:
            raise ValueError("门输出节点不能同时出现在输入列表中")
        self.func_name = self.kind
        self.initial = Value.coerce(self.initial)

    def evaluate(self, input_values: list[Value]) -> Value:
        return GATE_FUNCTIONS[self.func_name](input_values)


@dataclass
class Wire:
    """带延迟模式的连线。

    :param delay: 传播延迟 d（物理时间单位，非负）。
    :param mode: TRANSPORT（保留每个边沿）或 INERTIAL（惯性延迟）。
    :param rejection: 惯性延迟抑制极限 r，要求 0 <= r <= d；
        缺省取 d（纯惯性）。TRANSPORT 模式下该参数固定为 0。
    """

    name: str
    source: str
    target: str
    delay: int
    mode: DelayMode
    rejection: Optional[int] = None
    initial: Value = Value.Z

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Wire 名称必须是非空字符串")
        if self.source == self.target:
            raise ValueError("连线的源节点与目标节点不能相同")
        self.delay = int(self.delay)
        if self.delay < 0:
            raise ValueError("连线延迟不能为负")
        self.mode = DelayMode(self.mode)
        if self.rejection is None:
            self.rejection = 0 if self.mode is DelayMode.TRANSPORT else self.delay
        else:
            self.rejection = int(self.rejection)
        if self.mode is DelayMode.TRANSPORT:
            # 传输延迟没有抑制窗口。
            self.rejection = 0
        if not 0 <= self.rejection <= self.delay:
            raise ValueError("抑制极限要求 0 <= rejection <= delay")
        self.initial = Value.coerce(self.initial)


@dataclass
class OscillationReport:
    """真正重复的零时延状态（振荡）检测报告。"""

    time: int
    microstep: int
    repeating_microstep: int
    node: str
    participants: Tuple[str, ...]
    forced: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "time": self.time,
            "microstep": self.microstep,
            "repeating_microstep": self.repeating_microstep,
            "node": self.node,
            "participants": list(self.participants),
            "forced": list(self.forced),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "OscillationReport":
        return cls(
            time=data["time"],
            microstep=data["microstep"],
            repeating_microstep=data["repeating_microstep"],
            node=data["node"],
            participants=tuple(data["participants"]),
            forced=tuple(data["forced"]),
        )
