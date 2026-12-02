"""快照目录：非空键段与物理页读页费用。

目录按键空间列出若干**非空键段**，每段是连续的一维键区间
``[lo, hi]``（含端点），带有承载它的物理页号和读该段所需的页费用。
一个物理页可以承载多个键段；同一执行窗口里同一物理页只收一次
读页费，费用取该页各段费用的最大值（按最大值收费可覆盖任意单段
估价，且不会少计）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    """一个非空键段：键区间 [lo, hi]、物理页号、读页费用。"""

    lo: int
    hi: int
    page: int
    read_cost: int

    def __post_init__(self) -> None:
        if self.lo < 0 or self.hi < self.lo:
            raise ValueError(f"非法键段: {self}")
        if self.read_cost < 0:
            raise ValueError("读页费用不能为负")

    @property
    def length(self) -> int:
        return self.hi - self.lo + 1


def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """把若干含端点的整数区间合并为互不相交、按起点有序的区间列表。"""
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[list[int]] = []
    cur_lo, cur_hi = ordered[0]
    for lo, hi in ordered[1:]:
        if lo <= cur_hi + 1:
            if hi > cur_hi:
                cur_hi = hi
        else:
            merged.append([cur_lo, cur_hi])
            cur_lo, cur_hi = lo, hi
    merged.append([cur_lo, cur_hi])
    return [(lo, hi) for lo, hi in merged]


def overlap_length(lo_a: int, hi_a: int, lo_b: int, hi_b: int) -> int:
    """两个含端点整数区间交集中的整数个数（不相交时为 0）。"""
    lo = max(lo_a, lo_b)
    hi = min(hi_a, hi_b)
    return hi - lo + 1 if lo <= hi else 0


@dataclass(frozen=True)
class Catalog:
    """归一化后的快照目录。"""

    segments: tuple[Segment, ...]
    pages: tuple[int, ...]
    page_fee: dict[int, int]

    @property
    def page_count(self) -> int:
        return len(self.pages)


def build_catalog(segments: list[Segment]) -> Catalog:
    """校验并归一化目录，确定每个物理页的合并读页费。

    物理页号相同的键段合并记账：该页费用 = 各段 read_cost 的最大值。
    """
    page_fee: dict[int, int] = {}
    for seg in segments:
        page_fee[seg.page] = max(page_fee.get(seg.page, 0), seg.read_cost)
    # 题面约束：小目录最多十二个物理页（段数可以更多）。
    if len(page_fee) > 12:
        raise ValueError("物理页数量不能超过 12")
    pages = tuple(sorted(page_fee))
    ordered = tuple(sorted(segments, key=lambda s: (s.lo, s.hi)))
    return Catalog(segments=ordered, pages=pages, page_fee=page_fee)


def pages_touched(catalog: Catalog, lo: int, hi: int) -> list[int]:
    """键区间 [lo, hi] 的扫描会碰到哪些物理页（去重、有序）。"""
    touched = {
        seg.page
        for seg in catalog.segments
        if overlap_length(seg.lo, seg.hi, lo, hi) > 0
    }
    return sorted(touched)
