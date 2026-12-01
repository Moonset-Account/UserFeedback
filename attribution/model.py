"""设备归属核验库。

针对带有周期性浅痕的复印件，在给定演练设备（滚筒周长、每圈固定痕迹相位、
进纸方向、相邻走纸距离有限候选）与两叠纸的页级观测（可观测纵向区间、
带误差的痕迹位置）时，检验两叠纸能否来自同一连续作业。

核心几何约定（模拟器与求解器共用，保证结果可复算）：

* 页内纵向坐标 ``y``：从页面进纸参考边（前缘）沿走纸正方向量起，单位与
  滚筒周长一致（库本身不假设具体单位，所有长度使用同一单位即可）。
* 作业走纸坐标 ``X``：作业首页参考边位于 ``X = 0``；第 ``k`` 个页步
  （``k`` 为整数页序号）的页面参考边位于 ``X = k*d``，其中 ``d`` 是
  相邻走纸距离候选。
* 滚筒相位 ``u ∈ [0, C)``：沿滚筒周长坐标，``C`` 为滚筒周长。
* 方向符号 ``s ∈ {+1, -1}``：滚筒相位坐标随走纸坐标增长的方向与页内
  纵向正方向相同（``+1``）或相反（``-1``），即题面的“进纸方向”。
* 初相位 ``θ``：``X = 0`` 处与纸张接触的滚筒相位。

设备上每圈固定的痕迹位于相位 ``φ_m``（``0 ≤ φ_m < C``）。该痕迹在
第 ``k`` 页上的预测纵向位置满足连续转动关系::

    θ + s * (k*d + y) ≡ φ_m (mod C)

即::

    y = s * (φ_m + n*C - θ) - k*d,  n ∈ Z

同一作业内 ``θ``、``s``、``d`` 全局唯一，页序号 ``k`` 按实际分页/缺页
结构连续编号；不允许为每页或每叠纸另选初相位。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

#: 方向常量：滚筒相位与页内纵向坐标同向。
DIRECTION_FORWARD = 1
#: 方向常量：滚筒相位与页内纵向坐标反向（镜像进纸）。
DIRECTION_REVERSE = -1
VALID_DIRECTIONS = (DIRECTION_FORWARD, DIRECTION_REVERSE)

#: 浮点比较的数值容差（毫米级以下的舍入保护，不用于放宽题面误差）。
NUMERIC_EPS = 1e-9
#: 窗口端点包含判定的余量（远小于任何有意义的边界测试位移）。
WINDOW_EPS = 1e-7
#: 位置匹配容差附加的浮点余量。
MATCH_EPS = 1e-9


def _is_real_number(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


@dataclass(frozen=True)
class Mark:
    """一条观测痕迹。

    Attributes:
        position: 页内纵向观测位置 ``y``（与设备周长同一单位）。
        error: 位置误差半径 ``e ≥ 0``；真实位置满足
            ``|y_true - position| ≤ error``，匹配按闭区间判定。
        label: 可选的人工编号，仅用于报告展示，不参与计算。
    """

    position: float
    error: float = 0.0
    label: str | None = None

    def __post_init__(self) -> None:
        if not _is_real_number(self.position):
            raise ValueError(f"痕迹位置必须是有限数值，收到: {self.position!r}")
        if not _is_real_number(self.error) or float(self.error) < 0:
            raise ValueError(f"痕迹误差必须是非负有限数值，收到: {self.error!r}")
        object.__setattr__(self, "position", float(self.position))
        object.__setattr__(self, "error", float(self.error))


@dataclass(frozen=True)
class PageObservation:
    """一页纸的观测。

    Attributes:
        page_id: 页标识（在报告中回指）。
        interval: 可观测纵向区间 ``(lo, hi)``（闭区间）。区间外的预测痕迹
            视为窗外不可见，既不计漏记也不参与匹配。
        marks: 窗内记录到的痕迹（位置带误差）；允许为空（整页无记录）。
        job_index: 该页在作业连续页步轴上的整数序号 ``k``。给出时按实际
            分页/缺页结构直接使用；为 ``None`` 时由核验入口按证据顺序编号
            （两叠纸默认按 A 叠各页、B 叠各页首尾相接编号）。
    """

    page_id: str
    interval: tuple[float, float]
    marks: tuple[Mark, ...] = ()
    job_index: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.page_id, str) or not self.page_id:
            raise ValueError("page_id 必须是非空字符串")
        interval = self.interval
        if (
            not isinstance(interval, tuple)
            or len(interval) != 2
            or not all(_is_real_number(v) for v in interval)
        ):
            raise ValueError(f"interval 必须是两个有限数值组成的 (lo, hi)，收到: {interval!r}")
        lo, hi = float(interval[0]), float(interval[1])
        if lo > hi:
            raise ValueError(f"可观测区间要求 lo <= hi，收到 ({lo}, {hi})")
        marks = tuple(self.marks)
        for m in marks:
            if not isinstance(m, Mark):
                raise TypeError("PageObservation.marks 必须全部是 Mark 实例")
        if self.job_index is not None:
            if isinstance(self.job_index, bool) or not isinstance(self.job_index, int):
                raise TypeError("job_index 必须是 int 或 None")
        object.__setattr__(self, "interval", (lo, hi))
        object.__setattr__(self, "marks", marks)

    @property
    def lo(self) -> float:
        return self.interval[0]

    @property
    def hi(self) -> float:
        return self.interval[1]


@dataclass(frozen=True)
class Stack:
    """一叠有序纸页。

    栈内页序即证据给出的物理页序；缺页造成的页步跳变通过
    :attr:`PageObservation.job_index` 或核验入口的 ``gap_candidates`` 表达，
    库本身不会在栈内为每页重置相位。
    """

    stack_id: str
    pages: tuple[PageObservation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.stack_id, str) or not self.stack_id:
            raise ValueError("stack_id 必须是非空字符串")
        pages = tuple(self.pages)
        if not pages:
            raise ValueError(f"纸叠 {self.stack_id!r} 至少需要一页")
        for p in pages:
            if not isinstance(p, PageObservation):
                raise TypeError("Stack.pages 必须全部是 PageObservation 实例")
        ids = [p.page_id for p in pages]
        if len(set(ids)) != len(ids):
            raise ValueError(f"纸叠 {self.stack_id!r} 内 page_id 重复: {ids}")
        object.__setattr__(self, "pages", pages)

    def __len__(self) -> int:
        return len(self.pages)


@dataclass(frozen=True)
class DeviceSpec:
    """一台演练设备的归属参数。

    Attributes:
        device_id: 设备唯一标识。
        drum_circumference: 滚筒周长 ``C > 0``。
        mark_positions: 每圈固定的痕迹相位列表 ``φ_m``，均须落在
            ``[0, C)``；同一相位在每圈重复出现。
        feed_spacings: 相邻走纸距离 ``d`` 的有限候选（必须非空，均 ``> 0``）。
        feed_direction: 设备声明的进纸方向。可给单个 ``+1/-1``，也可给
            候选序列（如 ``(1, -1)``）表示该设备两种方向都在核验范围内。
            求解器只会在这些方向中搜索。
        note: 可选说明。
    """

    device_id: str
    drum_circumference: float
    mark_positions: tuple[float, ...]
    feed_spacings: tuple[float, ...]
    feed_direction: int | Sequence[int] = DIRECTION_FORWARD
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.device_id, str) or not self.device_id:
            raise ValueError("device_id 必须是非空字符串")
        if not _is_real_number(self.drum_circumference) or float(self.drum_circumference) <= 0:
            raise ValueError("drum_circumference 必须是正有限数值")
        c = float(self.drum_circumference)

        phases = tuple(float(p) for p in self.mark_positions)
        if not phases:
            raise ValueError(f"设备 {self.device_id!r} 的 mark_positions 不能为空")
        for phi in phases:
            if not math.isfinite(phi) or not (0.0 <= phi < c):
                raise ValueError(
                    f"设备 {self.device_id!r} 的痕迹相位必须落在 [0, C={c}) 内，收到 {phi}"
                )

        spacings = tuple(float(d) for d in self.feed_spacings)
        if not spacings:
            raise ValueError(f"设备 {self.device_id!r} 的 feed_spacings 有限候选不能为空")
        for d in spacings:
            if not math.isfinite(d) or d <= 0:
                raise ValueError(f"设备 {self.device_id!r} 的走纸距离候选必须为正数，收到 {d}")

        fd = self.feed_direction
        if isinstance(fd, bool):
            raise ValueError("feed_direction 只能是 +1 或 -1（或其序列）")
        if isinstance(fd, int):
            dirs = (int(fd),)
        else:
            try:
                dirs = tuple(int(x) for x in fd)
            except TypeError as exc:  # pragma: no cover - 防御性
                raise TypeError("feed_direction 必须是 int 或 int 序列") from exc
        if not dirs or any(s not in VALID_DIRECTIONS for s in dirs):
            raise ValueError("feed_direction 只能包含 +1 与 -1")
        # 去重并保持顺序。
        allowed = tuple(dict.fromkeys(dirs))

        object.__setattr__(self, "drum_circumference", c)
        object.__setattr__(self, "mark_positions", phases)
        object.__setattr__(self, "feed_spacings", spacings)
        object.__setattr__(self, "feed_directions", allowed)

    @property
    def allowed_directions(self) -> tuple[int, ...]:
        """该设备允许搜索的进纸方向元组。"""
        return self.feed_directions  # type: ignore[attr-defined]

    def __str__(self) -> str:
        dirs = "/".join("+" if s == 1 else "-" for s in self.allowed_directions)
        return (
            f"DeviceSpec({self.device_id}, C={self.drum_circumference:g}, "
            f"phi={tuple(round(p, 6) for p in self.mark_positions)}, "
            f"d={self.feed_spacings}, s=[{dirs}])"
        )
