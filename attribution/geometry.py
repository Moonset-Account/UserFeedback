"""连续转动模型的几何运算与预测枚举。

本模块是“可复算”的核心：核验结果中的设备/方向/间隔/初相位可以直接调用
:func:`predict_positions` 重新算出每一页应出现的全部痕迹位置，与观测报告
中的匹配逐项对照。合成数据生成器 :mod:`attribution.synthetic` 也使用同一
公式，避免生成与求解两套模型不一致。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .model import MATCH_EPS, NUMERIC_EPS, WINDOW_EPS


def mod_circle(x: float, period: float) -> float:
    """把 ``x`` 映射到圆周坐标 ``[0, period)``。"""
    if period <= 0:
        raise ValueError("圆周周期必须为正数")
    return x - math.floor(x / period) * period


def circular_distance(a: float, b: float, period: float) -> float:
    """圆周上两点的最短距离（沿周长的毫米数），结果 ∈ ``[0, period/2]``。"""
    d = abs(mod_circle(a - b, period))
    return min(d, period - d)


def circular_mean(values: list[float] | tuple[float, ...], period: float) -> float | None:
    """圆周加权等权平均，返回 ``[0, period)``；空序列返回 ``None``。"""
    if not values:
        return None
    sx = 0.0
    cx = 0.0
    scale = 2.0 * math.pi / period
    for v in values:
        ang = scale * v
        sx += math.sin(ang)
        cx += math.cos(ang)
    if abs(sx) < 1e-15 and abs(cx) < 1e-15:
        # 票数在圆周上完全对冲（例如恰好均分在两侧），退化为第一票。
        return mod_circle(float(values[0]), period)
    ang = math.atan2(sx, cx) % (2.0 * math.pi)
    return mod_circle(ang / scale, period)


@dataclass(frozen=True)
class PredictedMark:
    """一条预测痕迹（某个固定相位在某一圈次的一次出现）。"""

    phase: float
    revolution: int
    position: float
    page_index: int
    direction: int
    spacing: float
    phase0: float
    circumference: float

    @property
    def global_x(self) -> float:
        """该痕迹在作业走纸坐标轴上的位置 ``X = k*d + y``。"""
        return self.page_index * self.spacing + self.position

    def to_dict(self) -> dict:
        return {
            "phase": self.phase,
            "revolution": self.revolution,
            "position": self.position,
            "page_index": self.page_index,
            "global_x": self.global_x,
        }


def _integer_range_for_lattice(b: float, step: float, lo: float, hi: float) -> tuple[int, int]:
    """求整数 n 使 ``lo <= b + n*step <= hi``（step 可负），带舍入保护。"""
    a1 = (lo - b) / step
    a2 = (hi - b) / step
    if a1 > a2:
        a1, a2 = a2, a1
    n_lo = math.ceil(a1 - NUMERIC_EPS)
    n_hi = math.floor(a2 + NUMERIC_EPS)
    return n_lo, n_hi


def predict_positions(
    *,
    circumference: float,
    mark_phases: Sequence[float] | tuple[float, ...],
    direction: int,
    spacing: float,
    phase: float,
    page_index: int,
    interval: tuple[float, float] | None = None,
) -> list[PredictedMark]:
    """枚举第 ``page_index`` 页在给定窗口内的全部预测痕迹。

    公式（见模块文档）::

        y(n) = s * (phi + n*C - theta) - k*d

    当 ``interval`` 给定时，只返回落在闭区间 ``[lo, hi]`` 内的预测；端点
    按包含处理（带 ``WINDOW_EPS`` 舍入余量）。``interval=None`` 时返回
    空列表——没有窗口就无法定义“可见范围”，调用方应总是提供窗口。
    """
    if direction not in (1, -1):
        raise ValueError("direction 只能是 +1 或 -1")
    if spacing <= 0 or circumference <= 0:
        raise ValueError("spacing 与 circumference 必须为正数")
    if interval is None:
        return []
    lo, hi = interval
    if lo > hi:
        raise ValueError("interval 要求 lo <= hi")

    kd = page_index * spacing
    theta = mod_circle(phase, circumference)
    result: list[PredictedMark] = []
    for phi in mark_phases:
        phi = mod_circle(phi, circumference)
        step = direction * circumference
        b = direction * (phi - theta) - kd
        n_lo, n_hi = _integer_range_for_lattice(b, step, lo, hi)
        # 额外放宽一圈扫描，随后用窗口余量精确过滤，防止边界舍入漏项。
        for n in range(n_lo - 1, n_hi + 2):
            y = b + n * step
            # 端点按闭区间包含；WINDOW_EPS 仅用于吸收同公式浮点舍入。
            if lo - WINDOW_EPS <= y <= hi + WINDOW_EPS:
                result.append(
                    PredictedMark(
                        phase=phi,
                        revolution=n,
                        position=float(y),
                        page_index=int(page_index),
                        direction=direction,
                        spacing=spacing,
                        phase0=theta,
                        circumference=circumference,
                    )
                )
    # 按页内位置排序，保证报告与匹配确定性。
    result.sort(key=lambda p: (p.position, p.phase, p.revolution))
    return result


def implied_phase(
    observed_position: float,
    page_index: int,
    direction: int,
    spacing: float,
    device_phase: float,
    circumference: float,
) -> float:
    """由一条观测痕迹与设备某个固定相位反推初相位投票值。

    由 ``θ + s*(k*d + y) ≡ φ (mod C)`` 得::

        θ_hat = (φ - s*(k*d + y)) mod C
    """
    return mod_circle(
        device_phase - direction * (observed_position + page_index * spacing),
        circumference,
    )


def residual_with_tolerance(
    observed_position: float, predicted_position: float, error: float
) -> tuple[float, bool]:
    """返回绝对残差与是否在该观测的误差闭区间内（含浮点余量）。"""
    dist = abs(observed_position - predicted_position)
    return dist, dist <= error + MATCH_EPS
