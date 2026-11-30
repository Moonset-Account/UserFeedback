"""半开整数区间 [start, end) 的纯函数工具。

所有区间均为半开区间，单位由调用方约定（字节偏移、版本字节坐标等）。
不依赖任何第三方库。
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

Interval = Tuple[int, int]


def normalize(ranges: Iterable[Interval]) -> List[Interval]:
    """校验并排序区间，要求 0 <= start < end，返回按起点排序的列表。"""
    result: List[Interval] = []
    for start, end in ranges:
        if not isinstance(start, int) or not isinstance(end, int):
            raise TypeError(f"区间端点必须为整数: {(start, end)!r}")
        if start < 0 or end <= start:
            raise ValueError(f"非法半开区间（要求 0 <= start < end）: {(start, end)!r}")
        result.append((start, end))
    result.sort(key=lambda item: item[0])
    return result


def merge(ranges: Iterable[Interval]) -> List[Interval]:
    """合并相交或相邻的区间，返回互不相交、有序的区间列表。"""
    merged: List[Interval] = []
    for start, end in normalize(ranges):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    return merged


def intersect(left: Interval, right: Interval) -> Interval | None:
    """两个区间的交集，无交集时返回 None。"""
    start = max(left[0], right[0])
    end = min(left[1], right[1])
    return (start, end) if start < end else None


def intersect_all(ranges: Sequence[Interval], window: Interval) -> List[Interval]:
    """取一组区间与 window 的交集并合并。"""
    pieces: List[Interval] = []
    for rng in ranges:
        hit = intersect(rng, window)
        if hit is not None:
            pieces.append(hit)
    return merge(pieces)


def subtract(window: Interval, covered: Sequence[Interval]) -> List[Interval]:
    """从 window 中扣除 covered（已合并区间），返回剩余缺口。"""
    gaps: List[Interval] = []
    cursor = window[0]
    for start, end in merge(covered):
        if start >= window[1]:
            break
        if start > cursor:
            gaps.append((cursor, start))
        if end > cursor:
            cursor = end
    if cursor < window[1]:
        gaps.append((cursor, window[1]))
    return gaps
