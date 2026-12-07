"""核心数据模型：读数、设备映射、卡格与判定结论。

灰阶宇宙固定为闭区间 ``[0, 255]`` 内的整数。设备映射表是一张覆盖全部
256 个整数输入级的有限表；一次翻拍等价于查表并立即取整。表内可以存
浮点数（例如合成数据里的 ``level * 0.5``），设备应用时按“四舍五入
（半数向上）”取整为整数；表内也可以直接存整数，此时取整为恒等操作。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable, Sequence


LEVEL_MIN = 0
LEVEL_MAX = 255
LEVEL_COUNT = LEVEL_MAX - LEVEL_MIN + 1
#: 全部合法整数灰阶（0..255）。
LEVELS: tuple[int, ...] = tuple(range(LEVEL_MIN, LEVEL_MAX + 1))


class Verdict(str, Enum):
    """争议像素判定结论。

    * ``CONSISTENT``：存在解释，且所有解释都落在同一翻拍代数上；
    * ``GENERATION_AMBIGUOUS``：存在解释，但涉及多个不同代数，
      代数无法确定——这不是证物不符；
    * ``INCONSISTENT``：不存在任何解释，才是证物不符。
    """

    CONSISTENT = "consistent"
    GENERATION_AMBIGUOUS = "generation_ambiguous"
    INCONSISTENT = "inconsistent"


def half_up_round(value: float) -> int:
    """四舍五入，半数向上（避免 Python 银行家舍入的不确定性）。"""

    import math

    return int(math.floor(float(value) + 0.5))


@dataclass(frozen=True)
class Reading:
    """卡格或像素的观测读数。

    ``lo == hi`` 时表示确定读数；否则表示只留下的闭区间读数
    ``[lo, hi]``。
    """

    lo: int
    hi: int

    def __post_init__(self) -> None:
        if not (
            isinstance(self.lo, int)
            and isinstance(self.hi, int)
            and not isinstance(self.lo, bool)
            and not isinstance(self.hi, bool)
        ):
            raise TypeError("Reading 边界必须为 int")
        if not (LEVEL_MIN <= self.lo <= self.hi <= LEVEL_MAX):
            raise ValueError("Reading 必须满足 0 <= lo <= hi <= 255")

    @classmethod
    def exact(cls, value: int) -> "Reading":
        """构造确定读数。"""

        return cls(int(value), int(value))

    @classmethod
    def between(cls, lo: int, hi: int) -> "Reading":
        """构造闭区间读数。"""

        return cls(int(lo), int(hi))

    @property
    def is_exact(self) -> bool:
        return self.lo == self.hi

    def contains(self, value: int) -> bool:
        return self.lo <= value <= self.hi

    def as_tuple(self) -> tuple[int, int]:
        return self.lo, self.hi


def _validate_level(value: int, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{what} 必须为 int")
    if not LEVEL_MIN <= value <= LEVEL_MAX:
        raise ValueError(f"{what} 必须落在 [0, 255] 内")
    return value


@dataclass(frozen=True)
class Device:
    """候选翻拍设备。

    :param name: 设备唯一名。
    :param table: 长度为 256 的有限灰阶映射表，``table[i]`` 是输入
        灰阶 ``i`` 经过该设备一次翻拍后的（可能为浮点的）输出；应用时
        立即按半数向上取整。
    """

    name: str
    table: tuple[float, ...]

    def __init__(self, name: str, table: Sequence[float]) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("设备名必须为非空字符串")
        frozen = tuple(table)
        if len(frozen) != LEVEL_COUNT:
            raise ValueError(f"映射表长度必须为 {LEVEL_COUNT}")
        for i, v in enumerate(frozen):
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                raise TypeError(f"table[{i}] 必须为数值")
            if not (LEVEL_MIN <= float(v) <= LEVEL_MAX):
                raise ValueError(f"table[{i}]={v} 超出 [0, 255]")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "table", frozen)

    def apply(self, level: int) -> int:
        """对单个整数灰阶做一次映射并立即取整。"""

        _validate_level(level, "输入灰阶")
        return half_up_round(self.table[level])


@dataclass(frozen=True)
class Cell:
    """阶梯卡上的一格。

    :param original: 该卡格已知的原始亮度（整数灰阶）。
    :param reading: 图片中该卡格的观测读数，可为确定值或闭区间。
    """

    original: int
    reading: Reading

    def __post_init__(self) -> None:
        _validate_level(self.original, "卡格原始亮度")
        if not isinstance(self.reading, Reading):
            raise TypeError("卡格读数必须为 Reading 实例")


@dataclass(frozen=True)
class DeviceOrdering:
    """已确认的设备先后限制（偏序约束集合）。

    每条约束 ``(a, b)`` 表示：在同一条设备序列中，只要 ``b`` 出现，
    ``a`` 就必须在它之前出现（``a`` 自身不出现时不强制）。允许重复
    使用设备；约束按设备名给出，构造时会解析为具体设备。
    """

    pairs: tuple[tuple[str, str], ...] = ()

    def __init__(self, pairs: Iterable[tuple[str, str]] = ()) -> None:
        normalized: list[tuple[str, str]] = []
        for pair in pairs:
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or not all(isinstance(x, str) for x in pair)
            ):
                raise ValueError("先后限制必须为 (str, str) 形式的二元组")
            a, b = pair
            if a == b:
                raise ValueError(f"设备 {a!r} 不能先于自身")
            normalized.append((a, b))
        object.__setattr__(self, "pairs", tuple(normalized))

    def is_empty(self) -> bool:
        return not self.pairs


def make_table(
    fn: Callable[[int], float],
) -> tuple[float, ...]:
    """用函数 ``fn(level) -> 数值`` 生成覆盖 0..255 的有限映射表。

    输出会被夹紧到 ``[0, 255]``，便于合成测试数据；设备应用时仍会
    再次做取整。
    """

    table: list[float] = []
    for level in range(LEVEL_COUNT):
        value = float(fn(level))
        if value < LEVEL_MIN:
            value = float(LEVEL_MIN)
        elif value > LEVEL_MAX:
            value = float(LEVEL_MAX)
        table.append(value)
    return tuple(table)


def make_identity_table() -> tuple[int, ...]:
    """生成恒等映射表（翻拍后灰阶不变）。"""

    return tuple(range(LEVEL_COUNT))
