"""机场偏移规则与本地/UTC 双向换算。

偏移规则用一组 *转移（Transition）* 描述：每个转移记录跳变发生的 UTC
时刻、跳变前后的偏移，以及跳变在本地挂钟上的形态：

* 秋令时折返（offset_before > offset_after）：本地挂钟重复一段，该段
  本地时间对应两个 UTC 瞬间（fold=0 第一次、fold=1 第二次）。
* 春令时跳跃（offset_before < offset_after）：本地挂钟跳过一段，缺口
  内的本地时间不存在，没有任何 UTC 记录。

本模块只做确定性的整数偏移运算，不读取系统时区数据库。
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


class FoldPolicy(Enum):
    """对秋令时重复本地时刻的选择策略。"""

    FIRST = "first"      # 只取折返前偏移对应的第一次（fold=0）
    SECOND = "second"    # 只取折返后偏移对应的第二次（fold=1）
    BOTH = "both"        # 两次都要，保留折返标记


class PieceKind(Enum):
    """本地->UTC 映射片段的形态。"""

    NORMAL = "normal"        # 普通时段，无歧义
    FOLD_FIRST = "fold_first"    # 折返窗口内第一次（fold=0）
    FOLD_SECOND = "fold_second"  # 折返窗口内第二次（fold=1）
    GAP = "gap"              # 春令时缺口，本地时间不存在，UTC 区间为空


class NonexistentLocalTime(ValueError):
    """本地时间落在春令时跳跃缺口内，不存在对应 UTC 瞬间。"""


class AmbiguousLocalTime(ValueError):
    """本地时间落在秋令时折返窗口内，有两个 UTC 瞬间，未指定 fold。"""


@dataclass(frozen=True)
class Transition:
    """一次偏移跳变。

    Attributes:
        at_utc: 跳变发生的 UTC 时刻。
        offset_before: 跳变前生效的 UTC 偏移（正为东）。
        offset_after: 跳变后生效的 UTC 偏移。
    """

    at_utc: datetime
    offset_before: timedelta
    offset_after: timedelta

    @property
    def is_fold(self) -> bool:
        """秋令时折返：偏移变小，挂钟重复。"""
        return self.offset_before > self.offset_after

    @property
    def is_gap(self) -> bool:
        """春令时跳跃：偏移变大，挂钟出现缺口。"""
        return self.offset_before < self.offset_after

    @property
    def local_skip(self) -> timedelta:
        """挂钟跳过/回退的时长（带符号：缺口为正、折返为负）。"""
        return self.offset_after - self.offset_before

    def validate(self) -> None:
        if self.offset_before == self.offset_after:
            raise ValueError("转移前后偏移相同，不构成跳变")
        if not isinstance(self.at_utc, datetime) or self.at_utc.tzinfo is not None:
            raise ValueError("at_utc 必须是 naive datetime（UTC 语义）")


@dataclass(frozen=True)
class UtcPiece:
    """本地查询区间切出的一个映射片段。

    Attributes:
        kind: 片段形态（普通/折返第一次/折返第二次/缺口）。
        local_start, local_end: 该片段覆盖的本地半开区间。
        utc_start, utc_end: 换算后的 UTC 半开区间；GAP 片段二者相等。
        fold: PEP 495 风格的折返标记，0 表示第一次、1 表示第二次、
            普通片段为 None。
        transition: 产生该片段的转移，普通片段为 None。
    """

    kind: PieceKind
    local_start: datetime
    local_end: datetime
    utc_start: datetime
    utc_end: datetime
    fold: int | None
    transition: Transition | None = None

    @property
    def is_empty_utc(self) -> bool:
        return self.utc_start == self.utc_end


@dataclass(frozen=True)
class _Window:
    """转移在本地挂钟上影响到的区间（半开）。"""

    local_start: datetime
    local_end: datetime
    transition: Transition


class OffsetSchedule:
    """一个机场的偏移规则及其双向换算。

    Args:
        transitions: 按 UTC 时刻升序排列的转移列表，转移窗口不得重叠。
        initial_offset: 第一个转移之前生效的偏移。
    """

    def __init__(
        self,
        transitions: list[Transition],
        initial_offset: timedelta,
    ) -> None:
        self._transitions = tuple(sorted(transitions, key=lambda t: t.at_utc))
        for t in self._transitions:
            t.validate()
        self._initial_offset = initial_offset
        windows = (self._build_window(t) for t in self._transitions)
        # 按本地挂钟顺序排列，极端偏移下 UTC 顺序与挂钟顺序未必一致
        self._windows: tuple[_Window, ...] = tuple(
            sorted(windows, key=lambda w: w.local_start)
        )
        self._check_disjoint_windows()
        # 供 offset_at_utc 二分使用的转移 UTC 时刻数组
        self._at_utc_keys = [t.at_utc for t in self._transitions]

    @property
    def transitions(self) -> tuple[Transition, ...]:
        return self._transitions

    @property
    def initial_offset(self) -> timedelta:
        return self._initial_offset

    # ------------------------------------------------------------------ #
    # 构造辅助
    # ------------------------------------------------------------------ #
    @staticmethod
    def _build_window(t: Transition) -> _Window:
        # 缺口：挂钟 [at+before, at+after)；折返：[at+after, at+before)
        lo = t.at_utc + min(t.offset_before, t.offset_after)
        hi = t.at_utc + max(t.offset_before, t.offset_after)
        return _Window(local_start=lo, local_end=hi, transition=t)

    def _check_disjoint_windows(self) -> None:
        for prev, nxt in zip(self._windows, self._windows[1:]):
            if nxt.local_start < prev.local_end:
                raise ValueError(
                    "转移窗口在本地挂钟上重叠，无法用单一偏移规则描述"
                )

    # ------------------------------------------------------------------ #
    # UTC -> 本地
    # ------------------------------------------------------------------ #
    def offset_at_utc(self, instant: datetime) -> timedelta:
        """某 UTC 瞬间生效的偏移。"""
        idx = bisect.bisect_right(self._at_utc_keys, instant) - 1
        if idx < 0:
            return self._initial_offset
        return self._transitions[idx].offset_after

    def utc_to_local(self, instant: datetime) -> datetime:
        """UTC 瞬间换算为本地挂钟时间（naive，fold 信息由 is_ambiguous 查）。"""
        return instant + self.offset_at_utc(instant)

    def is_ambiguous_utc(self, instant: datetime) -> bool:
        """该 UTC 瞬间是否处于秋令时折返窗口（即同一挂钟时间的第二次）。"""
        for t in self._transitions:
            if not t.is_fold:
                continue
            if t.at_utc <= instant < t.at_utc + (
                t.offset_before - t.offset_after
            ):
                return True
        return False

    # ------------------------------------------------------------------ #
    # 本地 -> UTC（单点）
    # ------------------------------------------------------------------ #
    def local_to_utc(self, wall: datetime, fold: int | None = None) -> datetime:
        """单个本地挂钟时刻换算为 UTC。

        Args:
            wall: naive 本地挂钟时间。
            fold: 折返窗口内必须显式给出 0（第一次）或 1（第二次）。
        Raises:
            NonexistentLocalTime: 落在春令时缺口内。
            AmbiguousLocalTime: 落在折返窗口内但未指定 fold。
        """
        window = self._window_at(wall)
        if window is None:
            return wall - self._normal_offset(wall)
        t = window.transition
        if t.is_gap:
            raise NonexistentLocalTime(
                f"{wall:%Y-%m-%d %H:%M:%S} 落在春令时缺口内，本地时间不存在"
            )
        if fold is None:
            raise AmbiguousLocalTime(
                f"{wall:%Y-%m-%d %H:%M:%S} 为秋令时重复时刻，需指定 fold"
            )
        if fold == 0:
            return wall - t.offset_before
        if fold == 1:
            return wall - t.offset_after
        raise ValueError("fold 只能是 0 或 1")

    def _window_at(self, wall: datetime) -> _Window | None:
        for w in self._windows:
            if w.local_start <= wall < w.local_end:
                return w
        return None

    def _normal_offset(self, wall: datetime) -> timedelta:
        """位于所有转移窗口之外时，该挂钟时刻对应的唯一生效偏移。"""
        # 找最后一个“挂钟窗口起点 <= wall”的转移，再按窗口位置判断
        result = self._initial_offset
        for w in self._windows:
            t = w.transition
            if w.local_start <= wall:
                # wall 在该窗口之后（窗口半开，等于终点也算之后）
                if wall >= w.local_end:
                    result = t.offset_after
                else:
                    # 落在窗口内，本函数不应被用于窗口内的点
                    continue
            else:
                break
        return result

    # ------------------------------------------------------------------ #
    # 本地半开区间 -> UTC 片段
    # ------------------------------------------------------------------ #
    def map_interval(
        self,
        local_start: datetime,
        local_end: datetime,
        policy: FoldPolicy,
    ) -> list[UtcPiece]:
        """把本地半开查询区间切成带折返/缺口标记的 UTC 片段。

        片段按本地时间顺序返回；GAP 片段的 UTC 区间为空，仅用于解释
        “缺失时段没有对应记录”。
        """
        if local_start > local_end:
            raise ValueError("本地查询区间起点不能晚于终点")
        if local_start == local_end:
            return []

        # 1. 用所有与查询区间相交的转移窗口切分原子段
        cuts = {local_start, local_end}
        for w in self._windows:
            if w.local_end <= local_start or w.local_start >= local_end:
                continue
            cuts.add(max(w.local_start, local_start))
            cuts.add(min(w.local_end, local_end))
        boundaries = sorted(cuts)

        pieces: list[UtcPiece] = []
        for seg_start, seg_end in zip(boundaries, boundaries[1:]):
            pieces.extend(self._map_atom(seg_start, seg_end, policy))
        return pieces

    def _map_atom(
        self,
        seg_start: datetime,
        seg_end: datetime,
        policy: FoldPolicy,
    ) -> list[UtcPiece]:
        window = self._window_at(seg_start)
        if window is None:
            offset = self._normal_offset(seg_start)
            return [
                UtcPiece(
                    kind=PieceKind.NORMAL,
                    local_start=seg_start,
                    local_end=seg_end,
                    utc_start=seg_start - offset,
                    utc_end=seg_end - offset,
                    fold=None,
                    transition=None,
                )
            ]

        t = window.transition
        if t.is_gap:
            # 春令时缺口：本地时间不存在，没有任何 UTC 记录
            return [
                UtcPiece(
                    kind=PieceKind.GAP,
                    local_start=seg_start,
                    local_end=seg_end,
                    utc_start=seg_end - t.offset_after,
                    utc_end=seg_end - t.offset_after,
                    fold=None,
                    transition=t,
                )
            ]

        # 秋令时折返：同一段挂钟对应两段 UTC。
        #
        # 语义（与 verify._row_matches_local_query 的逐条反查保持一致）：
        #   * FIRST  只保留第一次出现（fold=0）；
        #   * SECOND 保留第二次（fold=1），同时 fold=0 段在其自身 UTC 瞬间
        #     对应的本地时刻是唯一的（is_ambiguous_utc=False），不属于
        #     “被取舍的重复时刻”，因此也必须保留；
        #   * BOTH   两段都保留并各自携带折返标记。
        first = UtcPiece(
            kind=PieceKind.FOLD_FIRST,
            local_start=seg_start,
            local_end=seg_end,
            utc_start=seg_start - t.offset_before,
            utc_end=seg_end - t.offset_before,
            fold=0,
            transition=t,
        )
        second = UtcPiece(
            kind=PieceKind.FOLD_SECOND,
            local_start=seg_start,
            local_end=seg_end,
            utc_start=seg_start - t.offset_after,
            utc_end=seg_end - t.offset_after,
            fold=1,
            transition=t,
        )
        if policy is FoldPolicy.FIRST:
            return [first]
        if policy is FoldPolicy.SECOND:
            return [first, second]
        return [first, second]

    def merged_utc_intervals(
        self,
        local_start: datetime,
        local_end: datetime,
        policy: FoldPolicy,
    ) -> list[tuple[datetime, datetime]]:
        """map_interval 的便利形态：合并相邻/相交后的 UTC 半开区间列表。"""
        raw = [
            (p.utc_start, p.utc_end)
            for p in self.map_interval(local_start, local_end, policy)
            if not p.is_empty_utc
        ]
        return merge_intervals(raw)


def merge_intervals(
    intervals: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """把若干 UTC 半开区间合并为升序、互不相交的区间列表。"""
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[list[datetime]] = [list(ordered[0])]
    for start, end in ordered[1:]:
        # 半开区间：相接（start == 上一段 end）不算相交，不能合并
        if start < merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]
