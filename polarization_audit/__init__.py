"""偏振膜层次序鉴定库。

仅使用 Python 标准库（``fractions`` 精确有理运算），不依赖任何第三方包。

公开入口：
    authenticate     —— 给定膜层、照片、观测，枚举全部容许的膜层次序
    feasible_exposures —— 查询某个候选次序在单张照片下的全部可行整数曝光倍率
    Observation      —— 观测读数（自动区分精确 / 上饱和 / 下饱和）

核心数据类：
    Layer, Point, Photo, Solution, AuthenticationResult, UndeterminedPair
"""

from .core import (
    Layer,
    Point,
    Photo,
    Observation,
    ObservationKind,
    Solution,
    AuthenticationResult,
    UndeterminedPair,
    authenticate,
    feasible_exposures,
    reading_intensity,
)

__all__ = [
    "Layer",
    "Point",
    "Photo",
    "Observation",
    "ObservationKind",
    "Solution",
    "AuthenticationResult",
    "UndeterminedPair",
    "authenticate",
    "feasible_exposures",
    "reading_intensity",
]
