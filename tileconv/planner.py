"""水平条带规划器。

条带只沿输出行方向切分，每个条带覆盖整幅输出宽度。给定一个条带的输出
矩形，:func:`tileconv.chain.back_project` 会用与执行完全相同的层参数把
它精确推回每一层真正要读的全局坐标；裁剪到各层激活网格后的稠密工作
矩形面积计入“相邻层对同时驻留”的峰值，边界外的位置按需提供零、不占格。

最优切法的目标是使**重复读取原图格数**最少。由于所有条带对原图（第 0
层输入）的读取并集恒等于整图执行时的原图读取范围，最小化重复读取等价
于最小化各条带原图读取面积之和::

    重复读取格数 = sum(条带原图稠密读取面积) - 并集面积

规划器用精确动态规划枚举全部可行切法，比较键依次为：
``(原图读取面积之和, 条带数, 条带高度序列字典序)``。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tileconv.chain import (
    ChainSpec,
    LayerAnalysis,
    back_project,
    grid_dims,
    peak_pair_cells,
)
from tileconv.errors import PlanningError
from tileconv.geometry import Rect


@dataclass(frozen=True, slots=True)
class PlannedStrip:
    """一个已规划的水平条带。"""

    index: int
    output_rect: Rect
    read_rects: tuple[Rect, ...]
    stored_rects: tuple[Rect, ...]
    peak_pair_cells: int
    image_read_cells: int


@dataclass(frozen=True, slots=True)
class Plan:
    """覆盖整幅输出的条带切法及其资源账目。"""

    chain: ChainSpec
    scratch_budget: int
    strips: tuple[PlannedStrip, ...]
    strip_heights: tuple[int, ...]
    peak_pair_cells: int
    image_read_total: int
    image_read_union: int
    repeated_image_reads: int


# ---------------------------------------------------------------------------
# 并集面积
# ---------------------------------------------------------------------------
def union_area(rects: list[Rect]) -> int:
    """若干网格对齐矩形的并集格数（扫描线，逐行合并列区间）。"""
    live = [r for r in rects if not r.is_empty]
    if not live:
        return 0
    rows = sorted({r.top for r in live} | {r.bottom for r in live})
    total = 0
    for row_top, row_bottom in zip(rows, rows[1:]):
        intervals = sorted(
            (r.left, r.right)
            for r in live
            if r.top <= row_top and row_bottom <= r.bottom
        )
        cursor = merged_left = merged_right = 0
        for left, right in intervals:
            if cursor == 0 or left > merged_right:
                total += (row_bottom - row_top) * (
                    merged_right - merged_left if cursor else 0
                )
                merged_left, merged_right = left, right
            elif right > merged_right:
                merged_right = right
            cursor += 1
        total += (row_bottom - row_top) * (merged_right - merged_left)
    return total


# ---------------------------------------------------------------------------
# 单条带评估
# ---------------------------------------------------------------------------
def evaluate_strip(
    analyses: tuple[LayerAnalysis, ...],
    chain: ChainSpec,
    index: int,
    output_rect: Rect,
) -> PlannedStrip:
    read_rects, stored_rects = back_project(analyses, output_rect)
    peak = peak_pair_cells(stored_rects)
    return PlannedStrip(
        index=index,
        output_rect=output_rect,
        read_rects=tuple(read_rects),
        stored_rects=tuple(stored_rects),
        peak_pair_cells=peak,
        image_read_cells=stored_rects[0].area,
    )


def _finalize(
    chain: ChainSpec,
    budget: int,
    strips: list[PlannedStrip],
) -> Plan:
    image_total = sum(s.image_read_cells for s in strips)
    image_union = union_area([s.stored_rects[0] for s in strips])
    return Plan(
        chain=chain,
        scratch_budget=budget,
        strips=tuple(strips),
        strip_heights=tuple(s.output_rect.height for s in strips),
        peak_pair_cells=max(s.peak_pair_cells for s in strips),
        image_read_total=image_total,
        image_read_union=image_union,
        repeated_image_reads=image_total - image_union,
    )


# ---------------------------------------------------------------------------
# 精确动态规划
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class _DpState:
    cost: int
    strip_count: int
    heights: tuple[int, ...]
    strips: list[PlannedStrip] = field(default_factory=list)


def plan_strips(chain: ChainSpec, scratch_budget: int) -> Plan:
    """在 ``scratch_budget`` 个临时格内求最优水平条带切法。

    每个条带的“相邻层稠密工作矩形对”峰值都不得超过预算；不存在可行
    切法时抛出 :class:`~tileconv.errors.PlanningError`。
    """
    if scratch_budget <= 0:
        raise PlanningError("临时格数预算必须为正整数")
    analyses = tuple(_analyses(chain))
    out_rows = analyses[-1].output_rows
    out_cols = analyses[-1].output_cols

    # dp[r]：覆盖输出行 [0, r) 的最优切法；None 表示尚不可达。
    dp: list[_DpState | None] = [None] * (out_rows + 1)
    dp[0] = _DpState(cost=0, strip_count=0, heights=(), strips=[])

    for start in range(out_rows):
        current = dp[start]
        if current is None:
            continue
        for height in range(1, out_rows - start + 1):
            rect = Rect(start, 0, start + height, out_cols)
            strip = evaluate_strip(analyses, chain, current.strip_count, rect)
            if strip.peak_pair_cells > scratch_budget:
                continue
            candidate = _DpState(
                cost=current.cost + strip.image_read_cells,
                strip_count=current.strip_count + 1,
                heights=current.heights + (height,),
                strips=current.strips + [strip],
            )
            end = start + height
            incumbent = dp[end]
            if incumbent is None or _better(candidate, incumbent):
                dp[end] = candidate

    best = dp[out_rows]
    if best is None:
        raise PlanningError(
            f"临时格数预算 {scratch_budget} 内不存在能覆盖整幅输出 "
            f"（{out_rows} 行 × {out_cols} 列）的水平条带切法"
        )
    return _finalize(chain, scratch_budget, best.strips)


def _better(candidate: _DpState, incumbent: _DpState) -> bool:
    key_c = (candidate.cost, candidate.strip_count, candidate.heights)
    key_i = (incumbent.cost, incumbent.strip_count, incumbent.heights)
    return key_c < key_i


# ---------------------------------------------------------------------------
# 贪心：每次取预算内最高的条带，供测试与 DP 交叉验证
# ---------------------------------------------------------------------------
def plan_strips_greedy(chain: ChainSpec, scratch_budget: int) -> Plan:
    """贪心切法：从当前行起，取预算允许的最高条带，再继续下一条。"""
    if scratch_budget <= 0:
        raise PlanningError("临时格数预算必须为正整数")
    analyses = tuple(_analyses(chain))
    out_rows = analyses[-1].output_rows
    out_cols = analyses[-1].output_cols

    strips: list[PlannedStrip] = []
    start = 0
    while start < out_rows:
        chosen: PlannedStrip | None = None
        for height in range(1, out_rows - start + 1):
            rect = Rect(start, 0, start + height, out_cols)
            strip = evaluate_strip(analyses, chain, len(strips), rect)
            if strip.peak_pair_cells <= scratch_budget:
                chosen = strip
            else:
                break
        if chosen is None:
            raise PlanningError(
                f"输出行 {start} 起连 1 行高的条带都超出预算 {scratch_budget}"
            )
        strips.append(chosen)
        start = chosen.output_rect.bottom
    return _finalize(chain, scratch_budget, strips)


def _analyses(chain: ChainSpec) -> tuple[LayerAnalysis, ...]:
    # 延迟导入，避免与 chain 包初始化形成循环依赖。
    from tileconv.chain import analyze_chain

    return analyze_chain(chain)


def feasibility_table(chain: ChainSpec) -> list[tuple[Rect, int]]:
    """报告每个可能的输出矩形（按起点行、高度）的峰值格数，便于诊断。"""
    analyses = tuple(_analyses(chain))
    out_rows = analyses[-1].output_rows
    out_cols = analyses[-1].output_cols
    table: list[tuple[Rect, int]] = []
    for start in range(out_rows):
        for height in range(1, out_rows - start + 1):
            rect = Rect(start, 0, start + height, out_cols)
            _, stored = back_project(analyses, rect)
            table.append((rect, peak_pair_cells(stored)))
    return table
