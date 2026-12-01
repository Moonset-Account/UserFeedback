"""方言模式下的切词方式。

一次朗读固定一种方言模式，模式决定一条短语被切成几个词（段），
以及每个词包含多少音节。支持的切词策略：

``"as_words"``  按候选自身的词边界切分；
``"pairs"``     双音节切词，每个词两个音节；
``"whole"``     整句不切，整条短语是一个词；
整数序列        显式给出每段音节数，各段之和必须等于音节总数。

边界统一表示为「前缀累计音节数」元组，且不含总长度本身，
例如三段长度 ``(2, 3, 1)`` 的边界为 ``(2, 5)``。
"""

from __future__ import annotations

from typing import List, Sequence, Tuple


def cumulative_boundaries(word_lengths: Sequence[int]) -> Tuple[int, ...]:
    """词长元组 -> 前缀累计边界元组（不含总长度）。"""
    total = 0
    bounds: List[int] = []
    for w in word_lengths:
        w = int(w)
        if w <= 0:
            raise ValueError("每段音节数必须为正整数")
        total += w
        bounds.append(total)
    bounds.pop()  # 不含总长度
    return tuple(bounds)


def segment_candidate(
    syllable_count: int,
    own_word_lengths: Sequence[int],
    mode_policy: object,
) -> Tuple[int, ...]:
    """按模式策略返回切词后的各段音节长度。

    ``syllable_count``      候选短语的音节总数；
    ``own_word_lengths``    候选自身的词长（供 ``as_words`` 使用）；
    ``mode_policy``         模式策略，取值见模块文档。
    """

    n = int(syllable_count)
    if n <= 0:
        raise ValueError("候选至少包含一个音节")
    own = tuple(int(w) for w in own_word_lengths)
    if sum(own) != n or any(w <= 0 for w in own):
        raise ValueError("候选自身词长与音节总数不一致")

    if isinstance(mode_policy, str):
        if mode_policy == "as_words":
            return own
        if mode_policy == "pairs":
            if n % 2 != 0:
                raise ValueError(
                    f"pairs 模式要求偶数音节，得到 {n} 个音节"
                )
            return (2,) * (n // 2)
        if mode_policy == "whole":
            return (n,)
        raise ValueError(f"未知切词策略: {mode_policy!r}")

    if isinstance(mode_policy, (list, tuple)) and not isinstance(
        mode_policy, str
    ):
        lengths = tuple(int(w) for w in mode_policy)
        if any(w <= 0 for w in lengths):
            raise ValueError("显式切词的每段音节数必须为正整数")
        if sum(lengths) != n:
            raise ValueError(
                f"显式切词长度之和 {sum(lengths)} 不等于音节总数 {n}"
            )
        return lengths

    raise TypeError(f"无法识别的切词策略: {mode_policy!r}")


def prefix_cutoff(
    bounds: Sequence[int],
    total_length: int,
    segment_limit: int = 2,
) -> int:
    """返回前 ``segment_limit`` 段结束处的音节数。

    短语段数不足 ``segment_limit`` 时，前缀覆盖整条短语，返回
    ``total_length``。``bounds`` 为不含总长度的累计边界。
    """

    if segment_limit <= 0:
        raise ValueError("segment_limit 必须为正整数")
    if total_length <= 0:
        raise ValueError("total_length 必须为正整数")
    if len(bounds) < segment_limit:
        return int(total_length)
    return int(bounds[segment_limit - 1])
