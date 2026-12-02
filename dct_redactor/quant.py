"""量化、逆量化以及像素取整规则。"""

from __future__ import annotations

import math

PIXEL_MIN = 0
PIXEL_MAX = 255


def round_half_away(value: float) -> int:
    """半整数向远离零的方向舍入（half away from zero）。

    例如 2.5 -> 3、-2.5 -> -3、2.4 -> 2、-2.4 -> -2。
    用 floor(|x| + 0.5) 实现，避免浮点平台差异。
    """
    if value >= 0.0:
        return int(math.floor(value + 0.5))
    return -int(math.floor(-value + 0.5))


def quantize(coeff: float, step: int) -> int:
    """按量化步长做除法，半整数向远离零方向舍入。"""
    if step <= 0:
        raise ValueError("量化步长必须为正整数")
    return round_half_away(coeff / step)


def dequantize(q: int, step: int) -> float:
    """量化系数乘回步长。"""
    if step <= 0:
        raise ValueError("量化步长必须为正整数")
    return float(q * step)


def to_pixel(value: float) -> int:
    """像素取最近整数（半整数远离零），再限幅到 [0, 255]。"""
    r = round_half_away(value)
    if r < PIXEL_MIN:
        return PIXEL_MIN
    if r > PIXEL_MAX:
        return PIXEL_MAX
    return r
