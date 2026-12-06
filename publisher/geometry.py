"""精确扇区几何。

约定（与题面一致，且在 README 中固化）：

* 格心坐标取整数 ``(x, y)``，``x`` 轴向东、``y`` 轴向北；两个格心之间的
  方位向量就是整数差 ``(tx - sx, ty - sy)``，不做任何浮点角度运算。
* 预定义整数边界射线默认是 8 条罗盘射线，按**顺时针**次序排列，从东开始：
  东 ``(1, 0)``、东南 ``(1, -1)``、南 ``(0, -1)``、西南 ``(-1, -1)``、
  西 ``(-1, 0)``、西北 ``(-1, 1)``、北 ``(0, 1)``、东北 ``(1, 1)``。
* 扇区按顺时针编号：``S_k`` 是从边界射线 ``C_k`` 沿顺时针方向到
  ``C_{k+1}`` 的楔形。题面规定“扇区端点归顺时针一侧”，因此边界射线
  ``C_k`` 计入 ``S_k``（它顺时针一侧的扇区），而 ``C_{k+1}`` 不计入
  ``S_k``（它属于 ``S_{k+1}``）。也就是说半开区间为
  ``phi ∈ [45k, 45(k+1))``，其中 ``phi`` 是从东射线顺时针量起的角度。
* 路标允许的扇区宽度以“基础射线间隔数” ``w`` 给出（默认网格下
  ``w ∈ {1,2,4,8}``，对应 45/90/180/360 度）。合并扇区编号为
  ``base_k // w``，合并后的端点同样遵循上述归属规则（内部基础射线不再是
  该宽度下的扇区端点）。
* 起点与路标格心重合时方位向量为零，没有方向；该情形返回专用标签
  :data:`CENTER_SECTOR`（``-1``），它照常参与“同一串编号”的相等比较。

所有判定只用整数叉积：``cross(a, b) = a.x*b.y - a.y*b.x``。在上述窄楔形
（≤ 45°）内，顺时针锥 ``S_k`` 等价于
``cross(C_k, d) <= 0`` 且 ``cross(d, C_{k+1}) < 0``，端点归属由此精确控制。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Sequence

Cell = tuple[int, int]

#: 零长度方位（起点与路标同格心）的专用扇区标签。
CENTER_SECTOR: int = -1

#: 默认预定义整数边界射线，按顺时针次序、从东开始。
DEFAULT_CLOCKWISE_RAYS: tuple[Cell, ...] = (
    (1, 0),    # C0 东   math angle   0°
    (1, -1),   # C1 东南 math angle -45°
    (0, -1),   # C2 南   math angle -90°
    (-1, -1),  # C3 西南 math angle -135°
    (-1, 0),   # C4 西   math angle 180°
    (-1, 1),   # C5 西北 math angle 135°
    (0, 1),    # C6 北   math angle  90°
    (1, 1),    # C7 东北 math angle  45°
)

#: 与 :data:`DEFAULT_CLOCKWISE_RAYS` 一一对应的罗盘名称（顺时针编号）。
RAY_NAMES_CLOCKWISE: tuple[str, ...] = (
    "东", "东南", "南", "西南", "西", "西北", "北", "东北",
)


class GeometryError(ValueError):
    """几何输入或扇区定义不合法。"""


def cross(a: Cell, b: Cell) -> int:
    """整数叉积 ``a × b``；正值表示 b 在 a 的逆时针方向（夹角 < 180°）。"""
    return a[0] * b[1] - a[1] * b[0]


def bearing_vector(start: Cell, target: Cell) -> Cell:
    """以格心连线为准的方位向量 ``target - start``（整数坐标差）。"""
    if not (_is_int_pair(start) and _is_int_pair(target)):
        raise GeometryError(f"格坐标必须是整数对，得到 start={start!r}, target={target!r}")
    return (target[0] - start[0], target[1] - start[1])


def _is_int_pair(value: object) -> bool:
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    )


def width_steps_from_degrees(
    width_deg: int | float | Fraction | str,
    rays: Sequence[Cell] = DEFAULT_CLOCKWISE_RAYS,
) -> int:
    """把“扇区宽度（度）”换算成基础射线间隔数 ``w``。

    宽度必须是基础间隔角 ``360/len(rays)`` 的整数倍，且 ``len(rays)``
    能被 ``w`` 整除（保证整圆被等宽扇区完整划分）。
    """
    base_angle = Fraction(360, len(rays))
    try:
        width = width_deg if isinstance(width_deg, Fraction) else Fraction(str(width_deg))
    except (ValueError, TypeError) as exc:
        raise GeometryError(f"无法解析扇区宽度 {width_deg!r}") from exc
    steps = width / base_angle
    if steps.denominator != 1:
        raise GeometryError(
            f"扇区宽度 {width_deg!r}° 不对齐预定义射线网格"
            f"（基础间隔 {float(base_angle):g}°）"
        )
    w = int(steps)
    n = len(rays)
    if w < 1 or n % w != 0:
        raise GeometryError(
            f"扇区宽度对应 {w} 个基础间隔，无法把 {n} 条射线等分为扇区"
        )
    return w


def base_sector_index(
    direction: Cell,
    rays: Sequence[Cell] = DEFAULT_CLOCKWISE_RAYS,
) -> int:
    """返回方向在“单间隔扇区”中的顺时针编号 ``k``（0..n-1）。

    零向量返回 :data:`CENTER_SECTOR`。找不到唯一扇区时抛出
    :class:`GeometryError`（正常的整数方向在合法网格上必然命中且仅命中一次）。
    """
    if not _is_int_pair(direction):
        raise GeometryError(f"方位向量必须是整数对，得到 {direction!r}")
    dx, dy = direction
    if dx == 0 and dy == 0:
        return CENTER_SECTOR

    n = len(rays)
    hits: list[int] = []
    for k in range(n):
        c_k = rays[k]
        c_next = rays[(k + 1) % n]
        # S_k：C_k（含，端点归顺时针侧）→ C_{k+1}（不含，归 S_{k+1}）。
        if cross(c_k, direction) <= 0 and cross(direction, c_next) < 0:
            hits.append(k)
    if len(hits) == 1:
        return hits[0]
    raise GeometryError(
        f"方向 {direction!r} 命中 {len(hits)} 个基础扇区 {hits}；"
        f"射线网格 {tuple(rays)!r} 可能不合法"
    )


@dataclass(frozen=True)
class SectorGrid:
    """一套预定义整数边界射线 + 每扇区跨越的基础间隔数。

    >>> grid = SectorGrid()  # 默认 8 条罗盘射线、45° 一扇
    >>> grid.classify((1, 0))      # 东射线端点归顺时针侧 S0
    0
    >>> grid.classify((1, -1))     # 东南射线归 S1
    1
    >>> grid.classify((2, 1))      # 26.565°，落在东北—东之间的 S7
    7
    >>> coarse = SectorGrid(width_steps=2)  # 90° 一扇，共 4 扇
    >>> coarse.classify((0, -1))   # 南射线是 Q1 的顺时针侧起点
    1
    """

    rays: tuple[Cell, ...] = DEFAULT_CLOCKWISE_RAYS
    width_steps: int = 1

    def __post_init__(self) -> None:
        rays = tuple(self.rays)
        if len(rays) < 3:
            raise GeometryError("边界射线至少需要 3 条")
        for r in rays:
            if not _is_int_pair(r) or r == (0, 0):
                raise GeometryError(f"边界射线必须是非零整数向量：{r!r}")
        w = self.width_steps
        if not isinstance(w, int) or isinstance(w, bool) or w < 1:
            raise GeometryError(f"width_steps 必须是正整数，得到 {w!r}")
        if len(rays) % w != 0:
            raise GeometryError(
                f"width_steps={w} 不能整除射线数 {len(rays)}，无法等宽划分整圆"
            )
        object.__setattr__(self, "rays", rays)

    @property
    def base_count(self) -> int:
        """基础射线间隔数（默认 8）。"""
        return len(self.rays)

    @property
    def sector_count(self) -> int:
        """该宽度下的扇区总数。"""
        return len(self.rays) // self.width_steps

    @property
    def width_degrees(self) -> int:
        """每个播报扇区的宽度（度）。默认网格下为 45 的整数倍。"""
        return int(round(360 * self.width_steps / len(self.rays)))

    def base_index(self, direction: Cell) -> int:
        return base_sector_index(direction, self.rays)

    def classify(self, direction: Cell) -> int:
        """把整数方位向量归入该网格的扇区编号；零向量返回 ``CENTER_SECTOR``。"""
        k = self.base_index(direction)
        if k == CENTER_SECTOR:
            return CENTER_SECTOR
        return k // self.width_steps

    def classify_between(self, start: Cell, target: Cell) -> int:
        """等价于 ``classify(bearing_vector(start, target))``。"""
        return self.classify(bearing_vector(start, target))

    def sector_hint(self, sector: int) -> str:
        """给访客播报用的罗盘方位提示（不含编号策略细节）。"""
        if sector == CENTER_SECTOR:
            return "格心重合（无方位）"
        q = sector
        w = self.width_steps
        n = len(self.rays)
        if not (0 <= q < self.sector_count):
            raise GeometryError(f"扇区编号 {q} 超出 0..{self.sector_count - 1}")
        start_name = RAY_NAMES_CLOCKWISE[q * w] if n == 8 and self.rays == DEFAULT_CLOCKWISE_RAYS else f"射线{q * w}"
        if w == n:
            return "全向（360°）"
        end_idx = ((q + 1) * w) % n
        end_name = (
            RAY_NAMES_CLOCKWISE[end_idx]
            if n == 8 and self.rays == DEFAULT_CLOCKWISE_RAYS
            else f"射线{end_idx}"
        )
        if w == 1:
            return f"{start_name}侧"
        return f"{start_name}至{end_name}（顺时针 {self.width_degrees}°）"


def sector_index_between(
    start: Cell,
    target: Cell,
    sector_width_deg: int | float | Fraction | str = 45,
) -> int:
    """便捷函数：按给定扇区宽度（度）返回 ``start → target`` 的扇区编号。"""
    rays = DEFAULT_CLOCKWISE_RAYS
    w = width_steps_from_degrees(sector_width_deg, rays)
    return SectorGrid(rays=rays, width_steps=w).classify_between(start, target)


def all_integer_directions(limit: int = 12) -> Iterable[Cell]:
    """生成 ``[-limit, limit]^2`` 内全部非零整数向量（测试/校验用）。"""
    for dx in range(-limit, limit + 1):
        for dy in range(-limit, limit + 1):
            if dx != 0 or dy != 0:
                yield (dx, dy)
