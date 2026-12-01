"""领域模型：字模、观察、问题定义与动作。

本模块只描述“是什么”，不做任何推演。语义规则集中在 :mod:`machine`，
枚举所有相容历史的求解器在 :mod:`solver`。

坐标约定
--------
* 纸格按横向列号 ``c`` 索引，列号必须落在题面给定的移纸范围
  ``move_range``（闭区间 ``[col_min, col_max]``）内。
* 字模点阵用若干 ``(x, y)`` 点的集合表示，点坐标不参与移纸，只用于
  纸面可见点阵的叠加与判断。
* 两条带子（色带 ribbon、纠错带 correction）都是单向推进的线性带，
  每条带只有一个全局未知的“起始偏移”：带上观察到的第 ``k`` 个格
  （``k`` 从 0 起）对应击打/纠错序号 ``offset + k``。偏移在给定范围内
  整体取值，不能逐格另选。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet, List, Optional, Sequence, Tuple

#: 点阵中的一个点：(横向 x, 纵向 y)，坐标含义由题面给定，这里只做集合运算。
Dot = Tuple[int, int]
#: 字模标识（任意可哈希对象，通常取字符或名称）。
GlyphId = object


@dataclass(frozen=True)
class Glyph:
    """一个可击打字模：标识 + 固定点阵。"""

    name: GlyphId
    dots: FrozenSet[Dot]

    @staticmethod
    def of(name: GlyphId, dots: Sequence[Dot]) -> "Glyph":
        return Glyph(name=name, dots=frozenset(dots))


# ---------------------------------------------------------------------------
# 动作（每一步从该步的有限候选里选择一个）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Strike:
    """正常击打：在当前纸格叠上 ``glyph`` 字模点阵，并推进色带一格。

    击打后字车自动右移一列（机械打字机的回车推进语义）。
    """

    glyph: GlyphId


@dataclass(frozen=True)
class Backspace:
    """退格：只把字车左移一列，不碰纸、不碰任何带子。"""


@dataclass(frozen=True)
class Correct:
    """纠错键：推进独立纠错带一格，尝试提走当前位置最近一次仍在的
    同字模印迹。

    “同字模”指 ``glyph`` 与目标印迹的字模标识相同。若当前格没有仍在的
    同字模印迹，则纠错带照常推进、纸面不变（一次无效纠错）。
    """

    glyph: GlyphId


#: 单步可执行动作的并集类型。
Action = object


# ---------------------------------------------------------------------------
# 带上观察
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RibbonObservation:
    """色带上已辨认的印迹。

    ``cells`` 的第 ``k`` 项是带上第 ``k`` 个可辨认格看到的字模标识；
    实际对应的击打序号为 ``ribbon_offset + k``。
    """

    cells: Tuple[GlyphId, ...]


@dataclass(frozen=True)
class CorrectionObservation:
    """纠错带上已辨认的印迹（被提走字模的标识）。

    实际对应的纠错序号为 ``correction_offset + k``。无效纠错在纠错带上
    不留可辨认印迹，因此观察只约束真正提起了印迹的那些纠错步。
    """

    cells: Tuple[GlyphId, ...]


@dataclass(frozen=True)
class PaperObservation:
    """某纸格最终可见点阵的观察。

    ``observed`` 为该格辨认出的点集；为 ``None`` 表示该格未做观察
    （不施加约束）。观察必须与最终可见点阵**逐点相等**：既不能缺观察
    到的点，也不能多出点。
    """

    column: int
    observed: Optional[FrozenSet[Dot]]


# ---------------------------------------------------------------------------
# 问题定义
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Problem:
    """一次取证判定的完整输入。

    属性
    ----
    glyphs:
        本机可用字模表：标识 -> :class:`Glyph`。
    step_candidates:
        每一步的有限键位候选，第 ``t`` 步只能从 ``step_candidates[t]``
        中选一个动作。
    move_range:
        横向移纸范围 ``(col_min, col_max)``，字车所在列与击打/纠错落点
        都必须落在该闭区间内。
    start_column:
        初始空白状态下字车所在列。
    ribbon_observation, ribbon_offset_range:
        色带观察及其全局起始偏移的候选闭区间 ``(lo, hi)``。
    correction_observation, correction_offset_range:
        纠错带观察及其全局起始偏移的候选闭区间。
    paper_observations:
        各纸格的最终可见点阵观察（可空）。
    queries:
        待判定询问：每个询问是 ``(列, 字模标识)``，问该格是否**曾经**
        打过该字模（即便后来被纠错提起也算“曾经打过”）。
    """

    glyphs: dict
    step_candidates: Tuple[Tuple[Action, ...], ...]
    move_range: Tuple[int, int]
    start_column: int
    ribbon_observation: Optional[RibbonObservation]
    ribbon_offset_range: Tuple[int, int]
    correction_observation: Optional[CorrectionObservation]
    correction_offset_range: Tuple[int, int]
    paper_observations: Tuple[PaperObservation, ...] = field(default_factory=tuple)
    queries: Tuple[Tuple[int, GlyphId], ...] = field(default_factory=tuple)
    #: 构造时发现的重复字模标识（dict 会吞掉同名项，故在此显式留痕）。
    duplicate_glyph_names: Tuple[GlyphId, ...] = field(default_factory=tuple)

    @staticmethod
    def create(
        glyphs: Sequence[Glyph],
        step_candidates: Sequence[Sequence[Action]],
        move_range: Tuple[int, int],
        start_column: Optional[int] = None,
        ribbon_observation: Optional[RibbonObservation] = None,
        ribbon_offset_range: Tuple[int, int] = (0, 0),
        correction_observation: Optional[CorrectionObservation] = None,
        correction_offset_range: Tuple[int, int] = (0, 0),
        paper_observations: Sequence[PaperObservation] = (),
        queries: Sequence[Tuple[int, GlyphId]] = (),
    ) -> "Problem":
        """便于构造的工厂方法（接受普通序列，内部冻结）。"""
        glyph_table: dict = {}
        duplicates: List[GlyphId] = []
        for glyph in glyphs:
            if glyph.name in glyph_table:
                duplicates.append(glyph.name)
            glyph_table[glyph.name] = glyph
        return Problem(
            glyphs=glyph_table,
            duplicate_glyph_names=tuple(duplicates),
            step_candidates=tuple(tuple(step) for step in step_candidates),
            move_range=(int(move_range[0]), int(move_range[1])),
            start_column=(
                int(start_column) if start_column is not None else int(move_range[0])
            ),
            ribbon_observation=ribbon_observation,
            ribbon_offset_range=(int(ribbon_offset_range[0]), int(ribbon_offset_range[1])),
            correction_observation=correction_observation,
            correction_offset_range=(
                int(correction_offset_range[0]),
                int(correction_offset_range[1]),
            ),
            paper_observations=tuple(paper_observations),
            queries=tuple(queries),
        )

    # -- 便捷读取 --------------------------------------------------------
    @property
    def num_steps(self) -> int:
        return len(self.step_candidates)

    @property
    def col_min(self) -> int:
        return self.move_range[0]

    @property
    def col_max(self) -> int:
        return self.move_range[1]

    def glyph_dots(self, glyph_id: GlyphId) -> FrozenSet[Dot]:
        return self.glyphs[glyph_id].dots

    def paper_observation_map(self) -> dict:
        return {obs.column: obs.observed for obs in self.paper_observations}
