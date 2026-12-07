"""有限状态机模型：设备工况的概率有限状态机。

每条转移 (Transition) 携带：
  * 有理概率 probability（fractions.Fraction）
  * 包长 packet_length：None 表示该转移不产生任何包（纯静默转移），
    非负整数表示产生一个该长度的包
  * 经过的时隙数 duration（非负整数）

静默时隙同样属于观察范围：一个耗时 d 个时隙的转移在观察序列中
贡献 d 个位置，至多一个位置是包，其余位置均为静默符号 SILENCE。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from types import MappingProxyType
from typing import Mapping, Sequence

__all__ = ["Transition", "FSM", "as_fraction"]


def as_fraction(value: object, name: str = "probability") -> Fraction:
    """把概率输入精确转换为 Fraction。

    接受 int、Fraction 以及可被 Fraction 解析的有理字符串（如 "1/2"、"0.25"）。
    显式拒绝 float，避免二进制浮点引入不精确性。
    """
    if isinstance(value, bool):  # bool 是 int 的子类，这里按非法输入处理
        raise TypeError(f"{name} 必须是有理数，不能是布尔值")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name} 不是合法的有理数字符串: {value!r}") from exc
    raise TypeError(
        f"{name} 必须是 int / Fraction / 有理字符串，收到 {type(value)!r}"
    )


def _check_identifier(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise TypeError(f"{name} 必须是非空字符串，收到 {value!r}")
    return value


@dataclass(frozen=True)
class Transition:
    """一条带概率、包长和时隙耗时的状态转移。"""

    source: str
    target: str
    probability: Fraction
    duration: int
    packet_length: int | None = None

    def __post_init__(self) -> None:
        _check_identifier(self.source, "Transition.source")
        _check_identifier(self.target, "Transition.target")
        if isinstance(self.duration, bool) or not isinstance(self.duration, int):
            raise TypeError(f"duration 必须是非负整数，收到 {self.duration!r}")
        if self.duration < 0:
            raise ValueError(f"duration 必须是非负整数，收到 {self.duration}")
        if self.packet_length is not None:
            if isinstance(self.packet_length, bool) or not isinstance(
                self.packet_length, int
            ):
                raise TypeError(
                    f"packet_length 必须是非负整数或 None，收到 {self.packet_length!r}"
                )
            if self.packet_length < 0:
                raise ValueError(f"packet_length 必须非负，收到 {self.packet_length}")
        prob = as_fraction(self.probability, "Transition.probability")
        if prob <= 0:
            raise ValueError(f"转移概率必须严格为正，收到 {prob}")
        # frozen dataclass 下借助 object.__setattr__ 规范化字段
        object.__setattr__(self, "probability", prob)


@dataclass(frozen=True)
class FSM:
    """设备工况的概率有限状态机。

    有出边的状态，其所有出边概率之和必须恰好为 1（精确有理比较）；
    没有出边的状态是终止状态，观察窗剩余时隙全部记为静默。

    states 可省略，此时由初始状态与全部转移引用到的状态自动推出。
    """

    initial_state: str
    transitions: tuple[Transition, ...]
    states: frozenset[str] = frozenset()
    _outgoing_cache: Mapping[str, tuple[Transition, ...]] = field(
        default_factory=dict, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        _check_identifier(self.initial_state, "initial_state")
        if not isinstance(self.transitions, tuple):
            object.__setattr__(self, "transitions", tuple(self.transitions))
        transitions = self.transitions
        for tr in transitions:
            if not isinstance(tr, Transition):
                raise TypeError(f"transitions 中存在非 Transition 元素: {tr!r}")

        referenced = {self.initial_state}
        for tr in transitions:
            referenced.add(tr.source)
            referenced.add(tr.target)
        if not self.states:
            object.__setattr__(self, "states", frozenset(referenced))
        elif not isinstance(self.states, frozenset):
            object.__setattr__(self, "states", frozenset(self.states))
        missing = referenced - self.states
        if missing:
            raise ValueError(f"转移引用了未声明的状态: {sorted(missing)}")
        if self.initial_state not in self.states:
            raise ValueError(f"初始状态 {self.initial_state!r} 不在状态集合中")

        outgoing: dict[str, tuple[Transition, ...]] = {}
        for tr in transitions:
            outgoing.setdefault(tr.source, ())
            outgoing[tr.source] = outgoing[tr.source] + (tr,)
        for state, edges in outgoing.items():
            total = sum((tr.probability for tr in edges), Fraction(0))
            if total != 1:
                raise ValueError(
                    f"状态 {state!r} 的出边概率之和必须恰好为 1，实际为 {total}"
                )
        object.__setattr__(
            self, "_outgoing_cache", MappingProxyType(outgoing)
        )
        _reject_zero_duration_cycles(self.states, outgoing)

    @property
    def outgoing(self) -> Mapping[str, tuple[Transition, ...]]:
        """状态 -> 出边元组（终止状态不在映射中）。"""
        return self._outgoing_cache


def _reject_zero_duration_cycles(
    states: frozenset[str], outgoing: Mapping[str, Sequence[Transition]]
) -> None:
    """拒绝完全由 0 时隙转移构成的环。

    0 时隙转移不占用任何观察位置，若成环则在同一时刻无限自我触发，
    无法在有限观察窗内给出良定义的分布，因此在建模阶段直接拒绝。
    """
    adjacency: dict[str, list[str]] = {s: [] for s in states}
    for state, edges in outgoing.items():
        for tr in edges:
            if tr.duration == 0:
                adjacency[state].append(tr.target)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {s: WHITE for s in states}

    def visit(node: str, stack: list[str]) -> None:
        color[node] = GRAY
        stack.append(node)
        for nxt in adjacency.get(node, ()):
            if color[nxt] == GRAY:
                cycle = stack[stack.index(nxt):] + [nxt]
                raise ValueError(
                    "存在 0 时隙转移构成的环: " + " -> ".join(cycle)
                )
            if color[nxt] == WHITE:
                visit(nxt, stack)
        stack.pop()
        color[node] = BLACK

    for state in states:
        if color[state] == WHITE:
            visit(state, [])
