"""二维整数卷积链的整图执行与分块执行。

两种执行路径共用同一套层参数和同一个单点卷积例程：

* :func:`run_full` 在整幅输入上逐层稠密执行，作为对齐基准；
* :func:`run_tiled` 按 :class:`~tileconv.planner.Plan` 的水平条带执行，
  每个条带先用 :func:`~tileconv.chain.back_project` 精确推回各层真正要读
  的全局坐标，只在这些稠密工作矩形内分配临时格；边界外的零按需提供。

网格统一表示为 ``dict[(row, col)] -> int``，因此只存储工作矩形内的点，
稀疏与否都能直接按全局坐标索引，也方便逐点比较两条执行路径。
"""

from __future__ import annotations

from dataclasses import dataclass

from tileconv.chain import ChainSpec, analyze_chain, back_project
from tileconv.geometry import Rect
from tileconv.layers import Conv2DSpec
from tileconv.planner import Plan, PlannedStrip, plan_strips

Grid = dict[tuple[int, int], int]


@dataclass(frozen=True, slots=True)
class TileRunResult:
    """分块执行的结果与账目。"""

    output: Grid
    plan: Plan
    per_strip_outputs: tuple[Grid, ...]


# ---------------------------------------------------------------------------
# 单点卷积
# ---------------------------------------------------------------------------
def _read_input(grid: Grid, row: int, col: int, rows: int, cols: int) -> int:
    """读取一个输入格；落在激活网格外（填充/越界）一律按零提供。"""
    if 0 <= row < rows and 0 <= col < cols:
        return grid.get((row, col), 0)
    return 0


def _conv_point(
    spec: Conv2DSpec,
    grid: Grid,
    rows: int,
    cols: int,
    out_row: int,
    out_col: int,
) -> int:
    """用互相关定义计算单个输出点，再做逐点截断。"""
    total = spec.bias
    for ky, weight_row in enumerate(spec.weights):
        in_row = (
            out_row * spec.stride_rows - spec.pad_top + ky * spec.dilation_rows
        )
        for kx, weight in enumerate(weight_row):
            in_col = (
                out_col * spec.stride_cols - spec.pad_left + kx * spec.dilation_cols
            )
            total += weight * _read_input(grid, in_row, in_col, rows, cols)
    return spec.clip_value(total)


def _run_layer_rect(
    spec: Conv2DSpec,
    grid: Grid,
    in_rows: int,
    in_cols: int,
    output_rect: Rect,
) -> Grid:
    """只在给定输出矩形内执行一层，返回该矩形上的输出网格。"""
    result: Grid = {}
    for row in range(output_rect.top, output_rect.bottom):
        for col in range(output_rect.left, output_rect.right):
            result[(row, col)] = _conv_point(
                spec, grid, in_rows, in_cols, row, col
            )
    return result


# ---------------------------------------------------------------------------
# 整图执行（基准）
# ---------------------------------------------------------------------------
def run_full(chain: ChainSpec, image: Grid) -> Grid:
    """在整幅图上逐层稠密执行整条卷积链。"""
    analyses = analyze_chain(chain)
    grid: Grid = dict(image)
    for analysis in analyses:
        out_rect = Rect(
            0, 0, analysis.output_rows, analysis.output_cols
        )
        grid = _run_layer_rect(
            analysis.spec,
            grid,
            analysis.input_rows,
            analysis.input_cols,
            out_rect,
        )
    return grid


# ---------------------------------------------------------------------------
# 分块执行
# ---------------------------------------------------------------------------
def run_tiled(
    chain: ChainSpec,
    image: Grid,
    scratch_budget: int,
    plan: Plan | None = None,
) -> TileRunResult:
    """按水平条带分块执行整条卷积链。

    ``plan`` 省略时先用 :func:`plan_strips` 在预算内求最优切法。
    每个条带独立推回坐标、逐层计算，最终把各条带的末层输出拼回与
    :func:`run_full` 同一全局坐标的整幅输出。
    """
    if plan is None:
        plan = plan_strips(chain, scratch_budget)
    analyses = analyze_chain(chain)
    dims = [(a.input_rows, a.input_cols) for a in analyses]
    last = analyses[-1]
    dims.append((last.output_rows, last.output_cols))

    output: Grid = {}
    per_strip: list[Grid] = []
    for strip in plan.strips:
        strip_output = _run_strip(chain, image, strip, dims)
        if set(strip_output) & set(output):
            raise RuntimeError("条带输出出现重叠，规划器存在缺陷")
        output.update(strip_output)
        per_strip.append(strip_output)

    expected = last.output_rows * last.output_cols
    if len(output) != expected:
        raise RuntimeError(
            f"条带拼接后只有 {len(output)} 个输出点，期望 {expected} 个"
        )
    return TileRunResult(output=output, plan=plan, per_strip_outputs=tuple(per_strip))


def _run_strip(
    chain: ChainSpec,
    image: Grid,
    strip: PlannedStrip,
    dims: list[tuple[int, int]],
) -> Grid:
    """执行单个条带：逐层只在推回得到的工作矩形内分配临时格。"""
    analyses = analyze_chain(chain)
    # 第 0 层输入工作矩形内的原图格从整图复制（缺失即 0）。
    image_rect = strip.stored_rects[0]
    grid: Grid = {
        (r, c): image.get((r, c), 0)
        for r in range(image_rect.top, image_rect.bottom)
        for c in range(image_rect.left, image_rect.right)
    }
    for index, analysis in enumerate(analyses):
        in_rows, in_cols = dims[index]
        # 第 index+1 层网格上的工作矩形，就是本层要产出的输出矩形。
        output_rect = strip.stored_rects[index + 1]
        grid = _run_layer_rect(
            analysis.spec, grid, in_rows, in_cols, output_rect
        )
    return grid


# ---------------------------------------------------------------------------
# 对齐与报告辅助
# ---------------------------------------------------------------------------
def diff_outputs(reference: Grid, tiled: Grid) -> list[tuple[tuple[int, int], int, int]]:
    """返回 ``(坐标, 整图值, 分块值)`` 形式的不一致点列表。"""
    mismatches: list[tuple[tuple[int, int], int, int]] = []
    for key in sorted(set(reference) | set(tiled)):
        if reference.get(key) != tiled.get(key):
            mismatches.append((key, reference.get(key, 0), tiled.get(key, 0)))
    return mismatches


def describe_read_ranges(strip: PlannedStrip) -> list[str]:
    """把一个条带各层的原始/裁剪读取矩形格式化为可读字符串。"""
    lines: list[str] = []
    for layer_index, (raw, stored) in enumerate(
        zip(strip.read_rects, strip.stored_rects)
    ):
        if layer_index == len(strip.read_rects) - 1:
            label = "末层输出目标"
        else:
            label = f"第{layer_index}层输入读取"
        lines.append(
            f"  {label}: 原始矩形{_fmt(raw)} 实际驻留{_fmt(stored)} "
            f"({stored.area} 格)"
        )
    return lines


def _fmt(rect: Rect) -> str:
    if rect.is_empty:
        return "[空]"
    return (
        f"行[{rect.top},{rect.bottom})×列[{rect.left},{rect.right})"
        f"={rect.height}×{rect.width}"
    )
