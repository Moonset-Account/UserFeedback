"""观察符号与可见序列分布。

时间被离散为等长时隙，观察窗含 window 个时隙（编号 0 .. window-1）。
可见序列是与时隙等长的元组，每个位置是：
  * SILENCE：该时隙没有包（静默时隙也在观察范围内）；
  * Packet(length)：该时隙观察到一个长度为 length 的包。

一个耗时 d 个时隙的转移在时间轴上占据 d 个连续时隙；除包所在时隙外，
其余时隙都贡献 SILENCE。发射模式：
  * "end"（默认）：包在转移最后一个时隙出现，即传输完成才发包；
    若转移在观察窗结束时仍未完成，窗内没有任何时隙能看到该包，
    已发生的时隙全部记为静默——对应“只算已经发生的时隙”。
  * "start"：包在转移第一个时隙出现，之后的时隙为静默；
    跨窗截断时第一个时隙仍在窗内，因此包仍可见。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Literal, TypeAlias

from .model import FSM, Transition

__all__ = [
    "SILENCE",
    "Silence",
    "Packet",
    "ObservationSymbol",
    "Word",
    "EmissionMode",
    "build_segment",
    "visible_distribution",
]

EmissionMode: TypeAlias = Literal["end", "start"]


class _Silence:
    """静默时隙的单例符号。"""

    _instance: "_Silence | None" = None

    def __new__(cls) -> "_Silence":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "SILENCE"

    def __str__(self) -> str:
        return "-"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Silence)

    def __hash__(self) -> int:
        return hash(_Silence)


SILENCE = _Silence()
Silence = _Silence


@dataclass(frozen=True)
class Packet:
    """某个时隙观察到的包，length 为包长。"""

    length: int

    def __post_init__(self) -> None:
        if isinstance(self.length, bool) or not isinstance(self.length, int):
            raise TypeError(f"包长必须是非负整数，收到 {self.length!r}")
        if self.length < 0:
            raise ValueError(f"包长必须非负，收到 {self.length}")

    def __str__(self) -> str:
        return f"P({self.length})"


ObservationSymbol: TypeAlias = _Silence | Packet
Word: TypeAlias = tuple[ObservationSymbol, ...]


def build_segment(
    transition: Transition,
    window: int,
    emission: EmissionMode = "end",
) -> Word:
    """构造一条转移在观察窗内贡献的可见片段。

    片段长度等于 min(transition.duration, window)：跨越观察窗末尾的
    未完成传输被截断，只保留窗内已经发生的时隙。
    """
    if window <= 0:
        return ()
    span = min(transition.duration, window)
    segment: list[ObservationSymbol] = [SILENCE] * span
    if transition.packet_length is not None and transition.duration > 0:
        if emission == "end":
            packet_index = transition.duration - 1
        elif emission == "start":
            packet_index = 0
        else:  # pragma: no cover - 由入口函数校验，这里只是防御
            raise ValueError(f"未知发射模式: {emission!r}")
        if packet_index < span:  # 截断后包所在时隙仍在窗内才可见
            segment[packet_index] = Packet(transition.packet_length)
    return tuple(segment)


def visible_distribution(
    fsm: FSM,
    window: int,
    emission: EmissionMode = "end",
) -> dict[Word, Fraction]:
    """计算 FSM 在给定观察窗下所有可见序列的精确概率分布。

    返回 {可见词: Fraction 概率}。内部不同路径合流到同一个可见词时，
    概率按有理数直接相加合并。所有词长度都等于 window，概率总和为 1。
    """
    if not isinstance(fsm, FSM):
        raise TypeError("fsm 必须是 FSM 实例")
    if isinstance(window, bool) or not isinstance(window, int):
        raise TypeError(f"window 必须是非负整数，收到 {window!r}")
    if window < 0:
        raise ValueError(f"window 必须非负，收到 {window}")
    if emission not in ("end", "start"):
        raise ValueError(f"emission 必须是 'end' 或 'start'，收到 {emission!r}")
    if window == 0:
        return {(): Fraction(1)}

    # buckets[t]：当前恰好在时隙 t 开始的前沿项。
    # 每项为 (当前 FSM 状态, 已生成的可见词, 累计精确概率)。
    buckets: list[list[tuple[str, Word, Fraction]]] = [
        [] for _ in range(window + 1)
    ]
    buckets[0].append((fsm.initial_state, (), Fraction(1)))
    distribution: dict[Word, Fraction] = {}
    remaining = window

    for t in range(window + 1):
        bucket = buckets[t]
        if not bucket:
            continue
        for state, word, mass in bucket:
            edges = fsm.outgoing.get(state)
            if not edges:
                # 终止状态：窗内剩余时隙全部为静默。
                finished = word + (SILENCE,) * (window - t)
                distribution[finished] = distribution.get(finished, Fraction(0)) + mass
                continue
            for tr in edges:
                segment = build_segment(tr, window - t, emission)
                new_word = word + segment
                new_mass = mass * tr.probability
                next_t = t + tr.duration
                if next_t >= window:
                    # 转移在窗内完成，或未完成传输在窗尾被截断。
                    if len(new_word) < window:
                        new_word = new_word + (SILENCE,) * (window - len(new_word))
                    distribution[new_word] = (
                        distribution.get(new_word, Fraction(0)) + new_mass
                    )
                else:
                    buckets[next_t].append((tr.target, new_word, new_mass))

    total = sum(distribution.values(), Fraction(0))
    if total != 1:  # 防御性不变量：良定义 FSM 下必然成立
        raise RuntimeError(f"内部分布概率之和应为 1，实际为 {total}")
    return distribution
