"""二维点与刚体变换（旋转 + 平移）的基础定义。

变换候选由调用方给定，本库只从给定集合中"共选一次"，本身不拟合参数。
点与变换均为不可变值对象，可安全地跨模块传递与缓存。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Union


@dataclass(frozen=True)
class Point:
    """二维采样点。也接受普通 ``(x, y)`` 元组，见 :meth:`coerce`。"""

    x: float
    y: float

    @staticmethod
    def coerce(value: "Point | tuple[float, float]") -> "Point":
        """把点或二元组统一成 :class:`Point`。"""
        if isinstance(value, Point):
            return value
        x, y = value
        return Point(float(x), float(y))

    def as_tuple(self) -> tuple[float, float]:
        return (self.x, self.y)


@dataclass(frozen=True)
class Transform:
    """先绕原点旋转 ``angle_rad``，再平移 ``(tx, ty)`` 的刚体变换。

    旋转采用标准数学约定（逆时针为正）::

        x' = x * cos(a) - y * sin(a) + tx
        y' = x * sin(a) + y * cos(a) + ty
    """

    angle_rad: float = 0.0
    tx: float = 0.0
    ty: float = 0.0
    name: str = ""

    def apply(self, point: Point | tuple[float, float]) -> Point:
        p = Point.coerce(point)
        c = math.cos(self.angle_rad)
        s = math.sin(self.angle_rad)
        return Point(
            p.x * c - p.y * s + self.tx,
            p.x * s + p.y * c + self.ty,
        )

    def apply_all(self, points) -> tuple[Point, ...]:
        return tuple(self.apply(p) for p in points)


PointLike = Union[Point, tuple[float, float]]


def squared_distance(a: PointLike, b: PointLike) -> float:
    """两点间平方欧氏距离（不开方，阈值也以平方距离登记）。"""
    pa = Point.coerce(a)
    pb = Point.coerce(b)
    dx = pa.x - pb.x
    dy = pa.y - pb.y
    return dx * dx + dy * dy
