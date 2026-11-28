"""离散字段区间工具。

区间统一使用半开整数区间 ``[start, end)``，与 Python 切片语义一致：
字段编号为 1..total_fields 时，全量区间写作 ``[1, total_fields + 1)``。
内部表示为 ``tuple[int, int]``，跨模块输出时转换为 ``list[int, int]``。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence


def normalize_ranges(ranges: Iterable[Sequence[int]]) -> list[tuple[int, int]]:
    """校验并规范化区间，返回按起点排序且互不重叠的区间列表。"""
    normalized: list[tuple[int, int]] = []
    for item in ranges:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in item)
        ):
            raise ValueError(f"区间必须是两个整数: {item!r}")
        start, end = item
        if start < 0 or end < 0 or end < start:
            raise ValueError(f"非法区间（需 0 <= start <= end）: {item!r}")
        if start == end:
            # 空区间不携带任何字段，直接丢弃
            continue
        normalized.append((start, end))
    normalized.sort()
    merged = merge_ranges(normalized)
    return merged


def merge_ranges(ranges: Iterable[Sequence[int]]) -> list[tuple[int, int]]:
    """合并相交或相邻（含端点相接）的区间。"""
    merged: list[tuple[int, int]] = []
    for start, end in normalize_input(ranges):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    return merged


def normalize_input(ranges: Iterable[Sequence[int]]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for item in ranges:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in item)
        ):
            raise ValueError(f"区间必须是两个整数: {item!r}")
        start, end = item
        if start < 0 or end < 0 or end < start:
            raise ValueError(f"非法区间（需 0 <= start <= end）: {item!r}")
        if start != end:
            result.append((start, end))
    result.sort()
    return result


def complement_ranges(
    internal: Iterable[Sequence[int]],
    total_fields: int,
) -> list[tuple[int, int]]:
    """返回页面内内部字段区间相对整页字段的补集（即公开字段区间）。"""
    if not isinstance(total_fields, int) or isinstance(total_fields, bool):
        raise ValueError("total_fields 必须是整数")
    if total_fields < 0:
        raise ValueError("total_fields 不能为负")
    public: list[tuple[int, int]] = []
    cursor = 1
    for start, end in merge_ranges(internal):
        if start > total_fields + 1 or end > total_fields + 1:
            raise ValueError(
                f"内部区间超出页面字段范围 [1, {total_fields}]: [{start}, {end})"
            )
        if start > cursor:
            public.append((cursor, start))
        if end > cursor:
            cursor = end
    if cursor <= total_fields:
        public.append((cursor, total_fields + 1))
    return public


def ranges_equal(
    left: Iterable[Sequence[int]],
    right: Iterable[Sequence[int]],
) -> bool:
    """两个区间集合在规范化后是否等价。"""
    return merge_ranges(left) == merge_ranges(right)


def to_json_ranges(ranges: Iterable[Sequence[int]]) -> list[list[int]]:
    """把内部 tuple 区间转为可 JSON 序列化的 list 形式。"""
    return [[start, end] for start, end in merge_ranges(ranges)]
