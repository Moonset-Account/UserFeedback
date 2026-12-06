"""输入与输出的数据模型。

坐标一律为整数格心坐标 ``(x, y)``：``x`` 向东递增，``y`` 向北递增。
:class:`Floor` 只承载“可通行格”定义域与校验；方位比较严格按格心连线
（见 :mod:`publisher.geometry`），不做沿墙寻路或遮挡判定。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Iterable, Sequence

from .geometry import (
    CENTER_SECTOR,
    DEFAULT_CLOCKWISE_RAYS,
    SectorGrid,
    width_steps_from_degrees,
)

Cell = tuple[int, int]


class PublisherError(Exception):
    """方位发布器的基础异常。"""


class InvalidProblem(PublisherError):
    """输入问题不合法（坐标越界、参数非法等）。"""


def to_fraction(value: int | float | Fraction | str) -> Fraction:
    """把代价参数精确化为 :class:`Fraction`，避免浮点求和改变最优选择。"""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # bool 是 int 子类，代价不接受布尔
        raise InvalidProblem(f"代价不能是布尔值：{value!r}")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(value)  # 二进制浮点的精确值；JSON 的 0.1 会成为 0.1 的精确二进制
    if isinstance(value, str):
        return Fraction(value)
    raise InvalidProblem(f"无法识别的代价类型 {type(value)!r}: {value!r}")


def _as_cell(value: Any, what: str) -> Cell:
    if (
        isinstance(value, (tuple, list))
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    ):
        return (int(value[0]), int(value[1]))
    raise InvalidProblem(f"{what} 必须是两个整数组成的格坐标，得到 {value!r}")


@dataclass(frozen=True, init=False)
class Floor:
    """楼层可通行格集合。

    显式提供 ``__init__`` 以完成坐标校验与去重归一化，因此
    ``dataclass(init=False)``；frozen 仍保证集合本身不可重新赋值。
    """

    cells: frozenset[Cell]

    def __init__(self, cells: Iterable[Cell]) -> None:
        normalized: set[Cell] = set()
        for c in cells:
            normalized.add(_as_cell(c, "可通行格"))
        object.__setattr__(self, "cells", frozenset(normalized))

    @classmethod
    def from_cells(cls, cells: Iterable[Cell]) -> "Floor":
        return cls(cells)

    @classmethod
    def from_ascii(
        cls,
        rows: Sequence[str],
        wall_chars: str = "#",
        passable_chars: str | None = None,
    ) -> "Floor":
        """从 ASCII 平面图构造楼层。

        每行一个字符串，列号即 ``x``；行自上而下对应 ``y`` 从高到低
        （即第一行是楼层最北侧），因此 ``y = len(rows)-1-row_index``。
        默认 ``#`` 为墙，其余字符（含 ``.``、空格、``S``、``L`` 等）均可通行；
        也可用 ``passable_chars`` 显式指定允许通行的字符集合。
        """
        if not rows:
            raise InvalidProblem("ASCII 楼层至少需要一行")
        width = len(rows[0])
        cells: list[Cell] = []
        for r, row in enumerate(rows):
            if len(row) != width:
                raise InvalidProblem(f"ASCII 楼层第 {r} 行宽度不一致")
            y = len(rows) - 1 - r
            for x, ch in enumerate(row):
                ok = ch in passable_chars if passable_chars is not None else ch not in wall_chars
                if ok:
                    cells.append((x, y))
        return cls(cells)

    def contains(self, cell: Cell) -> bool:
        return cell in self.cells

    def bounds(self) -> tuple[int, int, int, int]:
        if not self.cells:
            raise InvalidProblem("空楼层没有边界")
        xs = [c[0] for c in self.cells]
        ys = [c[1] for c in self.cells]
        return (min(xs), min(ys), max(xs), max(ys))


@dataclass(frozen=True)
class Landmark:
    """一个公开路标（公开房间）及其播报策略参数。

    :param id: 路标唯一标识（播报串中的位置键）。
    :param position: 路标格心坐标。
    :param sector_width_deg: 允许播报的扇区宽度（度），须对齐预定义射线网格，
        默认 45°（8 扇区）；可取 45/90/180/360。
    :param error_cost: 播报该路标扇区的误差代价（非负），计入方案总代价。
    :param mute_cost: 静音该路标的代价；``None`` 表示沿用
        :class:`Problem.default_mute_cost`（题面未规定静音代价，默认 0）。
    :param name: 访客播报中使用的可读名称，默认与 ``id`` 相同。
    """

    id: str
    position: Cell
    sector_width_deg: int | float | str = 45
    error_cost: int | float | Fraction | str = 1
    mute_cost: int | float | Fraction | str | None = None
    name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise InvalidProblem("路标 id 必须是非空字符串")
        object.__setattr__(self, "position", _as_cell(self.position, f"路标 {self.id} 的位置"))
        ec = to_fraction(self.error_cost)
        if ec < 0:
            raise InvalidProblem(f"路标 {self.id} 的误差代价不能为负：{ec}")
        object.__setattr__(self, "error_cost", ec)
        if self.mute_cost is not None:
            mc = to_fraction(self.mute_cost)
            if mc < 0:
                raise InvalidProblem(f"路标 {self.id} 的静音代价不能为负：{mc}")
            object.__setattr__(self, "mute_cost", mc)
        # 提前校验宽度与射线网格对齐。
        width_steps_from_degrees(self.sector_width_deg, DEFAULT_CLOCKWISE_RAYS)
        if not self.name:
            object.__setattr__(self, "name", self.id)

    @property
    def width_steps(self) -> int:
        return width_steps_from_degrees(self.sector_width_deg, DEFAULT_CLOCKWISE_RAYS)

    @property
    def width_degrees(self) -> int:
        return SectorGrid(width_steps=self.width_steps).width_degrees

    def grid(self, rays: Sequence[Cell] = DEFAULT_CLOCKWISE_RAYS) -> SectorGrid:
        w = width_steps_from_degrees(self.sector_width_deg, rays)
        return SectorGrid(rays=tuple(rays), width_steps=w)


@dataclass
class Problem:
    """一次方位发布的完整输入。

    :param floor: 楼层可通行格。
    :param actual: 实际起点（发布者已知；通常包含在 ``candidates`` 中）。
    :param candidates: 候选起点集合（重复坐标会去重并保持首次出现顺序）。
    :param k: 整条播报发布后，必须能生成同一串编号的候选起点最少数量。
    :param landmarks: 有序公开路标列表；播报顺序即该列表顺序。
    :param default_mute_cost: 未单独指定 ``mute_cost`` 的路标静音代价。
    :param rays: 预定义整数边界射线（默认 8 条罗盘射线）。
    :param check_floor: 是否校验所有坐标都在可通行格内。
    """

    floor: Floor
    actual: Cell
    candidates: Sequence[Cell]
    k: int
    landmarks: Sequence[Landmark]
    default_mute_cost: int | float | Fraction | str = 0
    rays: tuple[Cell, ...] = DEFAULT_CLOCKWISE_RAYS
    check_floor: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.floor, Floor):
            raise InvalidProblem("floor 必须是 Floor 实例")
        self.actual = _as_cell(self.actual, "实际起点")
        if not isinstance(self.k, int) or isinstance(self.k, bool) or self.k < 1:
            raise InvalidProblem(f"k 必须是 >= 1 的整数，得到 {self.k!r}")
        if not self.candidates:
            raise InvalidProblem("候选起点不能为空")
        deduped: list[Cell] = []
        seen: set[Cell] = set()
        for c in self.candidates:
            cell = _as_cell(c, "候选起点")
            if cell not in seen:
                seen.add(cell)
                deduped.append(cell)
        self.candidates = tuple(deduped)
        if not self.landmarks:
            raise InvalidProblem("至少需要一个公开路标（若无路标则没有方位可播报）")
        ids = [lm.id for lm in self.landmarks]
        if len(set(ids)) != len(ids):
            raise InvalidProblem(f"路标 id 必须唯一：{ids}")
        self.landmarks = tuple(self.landmarks)
        dmc = to_fraction(self.default_mute_cost)
        if dmc < 0:
            raise InvalidProblem("默认静音代价不能为负")
        self.default_mute_cost = dmc
        rays = tuple(self.rays)
        if len(rays) < 3 or any(
            not (isinstance(r, tuple) and len(r) == 2) or r == (0, 0) for r in rays
        ):
            raise InvalidProblem("rays 必须是非零整数向量序列")
        self.rays = rays

        if self.check_floor:
            offenders: list[str] = []
            if not self.floor.contains(self.actual):
                offenders.append(f"实际起点 {self.actual}")
            for c in self.candidates:
                if not self.floor.contains(c):
                    offenders.append(f"候选 {c}")
            for lm in self.landmarks:
                if not self.floor.contains(lm.position):
                    offenders.append(f"路标 {lm.id}@{lm.position}")
            if offenders:
                raise InvalidProblem(
                    "以下坐标不在楼层可通行格内：" + "；".join(offenders[:12])
                    + (" …" if len(offenders) > 12 else "")
                )

    def mute_cost_for(self, lm: Landmark) -> Fraction:
        return lm.mute_cost if lm.mute_cost is not None else self.default_mute_cost

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)


@dataclass(frozen=True)
class BroadcastEntry:
    """播报串中的一个位置（对应一个路标）。"""

    landmark_id: str
    landmark_name: str
    kind: str  # "sector" 或 "mute"
    sector: int | None  # kind=="sector" 时的扇区编号；mute 时为 None
    width_deg: int

    def token(self) -> str:
        return "M" if self.kind == "mute" else str(self.sector)


@dataclass(frozen=True)
class Broadcast:
    """发布给访客的整条播报（公开内容，绝不含候选起点集合）。"""

    entries: tuple[BroadcastEntry, ...]

    @property
    def sequence(self) -> tuple[int | None, ...]:
        """与路标顺序对齐的编号串：扇区编号为 int，静音位置为 ``None``。"""
        return tuple(e.sector if e.kind == "sector" else None for e in self.entries)

    @property
    def compact(self) -> str:
        """紧凑可观测串，如 ``L1=0|L2=M|L3=3``。"""
        return "|".join(f"{e.landmark_id}={e.token()}" for e in self.entries)

    def visitor_message(self) -> str:
        """生成给访客听的中文播报文案（仅含方位与静音说明）。"""
        lines = ["【无障碍方位播报】"]
        for i, e in enumerate(self.entries, start=1):
            if e.kind == "mute":
                lines.append(f"{i}. 路标「{e.landmark_name}」（{e.landmark_id}）：本路标暂不播报，已静音。")
            else:
                if e.sector == CENTER_SECTOR:
                    body = (
                        f"前往该公开房间的方位：起点与路标格心重合（零长度连线，"
                        f"记为中心标签 {CENTER_SECTOR}）。"
                    )
                else:
                    body = (
                        f"前往该公开房间的方位为第 {e.sector} 号扇区"
                        f"（扇区宽度 {e.width_deg}°；方位按格心连线比较，"
                        f"扇区端点归顺时针一侧，使用预定义整数边界射线）。"
                    )
                lines.append(
                    f"{i}. 路标「{e.landmark_name}」（{e.landmark_id}）：{body}"
                )
        lines.append("播报编号串：" + " ".join(e.token() for e in self.entries))
        return "\n".join(lines)
