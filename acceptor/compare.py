"""两台设备工况 FSM 的可见序列分布比较（协议验收）。

精确有理比较两边在同一观察窗下产生相同可见序列的总概率；
内部路径合流由 visible_distribution 负责合并。若两个分布不同，
给出最短的区分前缀（所有达到最短长度的前缀）以及两边各自的前缀概率。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from .model import FSM
from .observation import (
    ObservationSymbol,
    Packet,
    SILENCE,
    Word,
    visible_distribution,
)

__all__ = [
    "DistinguishingPrefix",
    "ComparisonResult",
    "prefix_marginal",
    "compare_machines",
    "accept_protocol",
    "format_symbol",
    "format_word",
]


@dataclass(frozen=True)
class DistinguishingPrefix:
    """一个最短区分前缀及其在两边的精确概率。"""

    prefix: tuple[ObservationSymbol, ...]
    probability_left: Fraction
    probability_right: Fraction


@dataclass(frozen=True)
class ComparisonResult:
    """协议验收结果。

    equivalent：两个可见序列分布是否完全相同；
    agreement_probability：两边产生完全相同可见序列的总概率（精确分数）；
    shortest_distinguishing_prefixes：分布不同时所有最短区分前缀，
      按 (静默优先、包长升序) 的规范序排列；分布相同时为空元组；
    distribution_left / distribution_right：窗内完整可见词分布。
    """

    equivalent: bool
    agreement_probability: Fraction
    shortest_distinguishing_prefixes: tuple[DistinguishingPrefix, ...]
    distribution_left: dict[Word, Fraction]
    distribution_right: dict[Word, Fraction]
    window: int
    emission: Literal["end", "start"]


def prefix_marginal(
    distribution: dict[Word, Fraction], length: int
) -> dict[tuple[ObservationSymbol, ...], Fraction]:
    """把完整词分布按前 length 个时隙折叠为前缀边缘分布。"""
    if length < 0:
        raise ValueError(f"前缀长度不能为负，收到 {length}")
    marginal: dict[tuple[ObservationSymbol, ...], Fraction] = {}
    for word, mass in distribution.items():
        if length > len(word):
            raise ValueError(
                f"前缀长度 {length} 超过可见词长度 {len(word)}"
            )
        prefix = word[:length]
        marginal[prefix] = marginal.get(prefix, Fraction(0)) + mass
    return marginal


def _sort_key(prefix: tuple[ObservationSymbol, ...]) -> tuple:
    # 静默排在包之前；包按长度升序。返回可比较的元组键。
    key: list[tuple[int, int]] = []
    for symbol in prefix:
        if symbol is SILENCE or isinstance(symbol, type(SILENCE)):
            key.append((0, 0))
        elif isinstance(symbol, Packet):
            key.append((1, symbol.length))
        else:  # pragma: no cover - 符号类型封闭
            raise TypeError(f"未知观察符号: {symbol!r}")
    return tuple(key)


def compare_machines(
    left: FSM,
    right: FSM,
    window: int,
    emission: Literal["end", "start"] = "end",
) -> ComparisonResult:
    """比较两台工况 FSM 在有限观察窗下的可见序列分布。"""
    dist_left = visible_distribution(left, window, emission)
    dist_right = visible_distribution(right, window, emission)

    # 产生完全相同可见序列的总概率（逐词取小后求和）。
    agreement = Fraction(0)
    for word, mass_left in dist_left.items():
        mass_right = dist_right.get(word, Fraction(0))
        agreement += min(mass_left, mass_right)

    if dist_left == dist_right:
        return ComparisonResult(
            equivalent=True,
            agreement_probability=Fraction(1),
            shortest_distinguishing_prefixes=(),
            distribution_left=dist_left,
            distribution_right=dist_right,
            window=window,
            emission=emission,
        )

    # 逐长度求前缀边缘，找到两边首次出现分歧的最短长度。
    distinguishing: tuple[DistinguishingPrefix, ...] = ()
    for length in range(1, window + 1):
        marginal_left = prefix_marginal(dist_left, length)
        marginal_right = prefix_marginal(dist_right, length)
        all_prefixes = set(marginal_left) | set(marginal_right)
        diffs = [
            DistinguishingPrefix(
                prefix=prefix,
                probability_left=marginal_left.get(prefix, Fraction(0)),
                probability_right=marginal_right.get(prefix, Fraction(0)),
            )
            for prefix in all_prefixes
            if marginal_left.get(prefix, Fraction(0))
            != marginal_right.get(prefix, Fraction(0))
        ]
        if diffs:
            distinguishing = tuple(sorted(diffs, key=lambda d: _sort_key(d.prefix)))
            break

    if not distinguishing:  # pragma: no cover - 分布不同则窗内必能找到分歧
        raise RuntimeError("分布不同但未能在观察窗内找到区分前缀")

    return ComparisonResult(
        equivalent=False,
        agreement_probability=agreement,
        shortest_distinguishing_prefixes=distinguishing,
        distribution_left=dist_left,
        distribution_right=dist_right,
        window=window,
        emission=emission,
    )


def accept_protocol(
    claimed: FSM,
    actual: FSM,
    window: int,
    emission: Literal["end", "start"] = "end",
) -> ComparisonResult:
    """协议验收入口：声称工况 vs 实际工况，语义同 compare_machines。"""
    return compare_machines(claimed, actual, window, emission)


def format_symbol(symbol: ObservationSymbol) -> str:
    """单个观察符号的可读表示：静默为 '-'，包为 'P(长度)'。"""
    if symbol is SILENCE or isinstance(symbol, type(SILENCE)):
        return "-"
    if isinstance(symbol, Packet):
        return f"P({symbol.length})"
    raise TypeError(f"未知观察符号: {symbol!r}")  # pragma: no cover


def format_word(word: tuple[ObservationSymbol, ...]) -> str:
    """可见词的可读表示，时隙符号之间用空格分隔。"""
    return " ".join(format_symbol(symbol) for symbol in word)
