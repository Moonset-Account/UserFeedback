"""年龄粗化层次与年龄区间兼容判断。

一个粗化层次把真实整数年龄映射成一个公开整数区间 (闭区间)。层次越粗,
区间越大, 代价越高。粗化是层次化的: 第 0 层是精确年龄 (单点区间),
之后每层的区间都不细于前一层。

片段角色携带一个年龄区间; 当公开区间与片段区间相交 (非空) 时, 观看者
无法排除该顶点。``WILDCARD_AGE`` 表示完全隐去年龄, 与任意区间兼容。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from .model import MAX_AGE, MIN_AGE

# 完全隐去年龄时使用的通配标记; bands_compatible 对它恒返回 True。
WILDCARD_AGE: tuple[int, int] | None = None


@dataclass(frozen=True)
class AgeLevel:
    """一层年龄粗化方案。

    Attributes:
        level: 层次编号, 0 为最细 (精确年龄)。
        label: 可读标签。
        cost: 对单个顶点采用该层次的代价。
        band_of: 真实年龄 -> 公开闭区间 (low, high)。
    """

    level: int
    label: str
    cost: int
    band_of: Callable[[int], tuple[int, int]]

    def __post_init__(self) -> None:
        if self.level < 0:
            raise ValueError("level 不能为负")
        if self.cost < 0:
            raise ValueError("cost 不能为负")


def _exact(age: int) -> tuple[int, int]:
    return (age, age)


def _five_year(age: int) -> tuple[int, int]:
    low = age - age % 5
    return (low, low + 4)


def _ten_year(age: int) -> tuple[int, int]:
    low = age - age % 10
    return (low, low + 9)


def _generation(age: int) -> tuple[int, int]:
    # 童年 0-17, 成年 18-64, 老年 65 及以上。
    if age < 18:
        return (0, 17)
    if age < 65:
        return (18, 64)
    return (65, MAX_AGE)


def _lifespan(_age: int) -> tuple[int, int]:
    return (MIN_AGE, MAX_AGE)


# (标签, 单顶点代价, 映射函数); 层次序号即列表下标。
_DEFAULT_LEVELS: tuple[tuple[str, int, Callable[[int], tuple[int, int]]], ...] = (
    ("exact", 0, _exact),
    ("5-year", 1, _five_year),
    ("10-year", 2, _ten_year),
    ("generation", 4, _generation),
    ("lifespan", 8, _lifespan),
)


class AgeScheme:
    """可配置的年龄粗化层次序列。"""

    def __init__(self, levels: tuple[AgeLevel, ...] | list[AgeLevel]) -> None:
        levels = tuple(levels)
        if not levels:
            raise ValueError("AgeScheme 至少需要一个层次")
        ordered = sorted(levels, key=lambda lv: lv.level)
        if [lv.level for lv in ordered] != list(range(len(ordered))):
            raise ValueError("层次编号必须是从 0 开始的连续整数")
        self._levels = ordered
        self._costs = tuple(lv.cost for lv in ordered)

    @property
    def levels(self) -> tuple[AgeLevel, ...]:
        return self._levels

    @property
    def depth(self) -> int:
        """层次数量; 顶点可选的最大层次下标为 depth - 1。"""
        return len(self._levels)

    def level(self, index: int) -> AgeLevel:
        return self._levels[index]

    def cost(self, index: int) -> int:
        return self._costs[index]

    def costs(self) -> tuple[int, ...]:
        return self._costs

    def band(self, age: int, level_index: int) -> tuple[int, int]:
        """返回某真实年龄在指定层次下的公开区间。"""
        if not (0 <= level_index < self.depth):
            raise ValueError("level_index 超出方案范围")
        return self._levels[level_index].band_of(age)


def default_age_scheme() -> AgeScheme:
    """返回内置五层方案: 精确 / 5 年 / 10 年 / 代际 / 全寿命。"""
    return AgeScheme(
        tuple(
            AgeLevel(level=idx, label=label, cost=cost, band_of=fn)
            for idx, (label, cost, fn) in enumerate(_DEFAULT_LEVELS)
        )
    )


def bands_compatible(published: Optional[tuple[int, int]],
                     required: tuple[int, int]) -> bool:
    """判断公开年龄区间是否与片段要求的区间兼容。

    兼容定义为两闭区间存在交集; 公开年龄被隐去 (None) 时恒兼容。
    粗化只会让公开区间变大, 因此兼容性随粗化单调变宽。
    """
    if published is None:
        return True
    low_p, high_p = published
    low_r, high_r = required
    return max(low_p, low_r) <= min(high_p, high_r)
