"""处理链执行引擎与保密影响（taint）传播。

语义保证
--------
每一级维护两个同尺寸阵列：

* ``values[y][x]``：该级输出的整数值（滤波按 :class:`FilterOp` 规则计算）；
* ``taint[y][x]``：该输出像素的计算依赖中是否包含任意**源坐标保密像素**。

传播完全基于取样的结构依赖，与保密像素当时的具体数值无关。因此把同一
原图保密区域内的像素全部换成另一组值后，两级（乃至整条链）的影响掩码、
遮盖范围以及所有未受影响的公开像素都完全一致；受影响像素在导出时统一
替换为固定灰阶。

边界规则：带权滤波越界采样一律钳制到最近像素（clamp-to-edge）。
零权重核位在遍历中直接跳过，既不参与取值，也不传播影响。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .model import (
    CropOp,
    FilterOp,
    MirrorOp,
    Rect,
    SampleOp,
    is_int,
    parse_chain,
)

Grid = list[list[int]]
Mask = list[list[bool]]


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

def validate_image(image: Any) -> Grid:
    """校验并复制小型整数二维像素阵列，返回全新的 ``list[list[int]]``。"""
    if not isinstance(image, (list, tuple)) or len(image) == 0:
        raise ValueError("图像必须是非空的二维整数像素阵列")
    rows: Grid = []
    width: int | None = None
    for r, row in enumerate(image):
        if not isinstance(row, (list, tuple)) or len(row) == 0:
            raise ValueError(f"第 {r} 行必须是非空的整数阵列")
        new_row: list[int] = []
        for c, value in enumerate(row):
            if not is_int(value):
                raise TypeError(f"像素 ({r}, {c}) 必须是整数，收到 {value!r}")
            new_row.append(int(value))
        if width is None:
            width = len(new_row)
        elif len(new_row) != width:
            raise ValueError(f"图像各行长度不一致：第 0 行宽 {width}，第 {r} 行宽 {len(new_row)}")
        rows.append(new_row)
    return rows


# ---------------------------------------------------------------------------
# 单个操作的执行：返回 (新值阵列, 新影响掩码)，不修改输入
# ---------------------------------------------------------------------------

def apply_crop(op: CropOp, values: Grid, taint: Mask) -> tuple[Grid, Mask]:
    height, width = len(values), len(values[0])
    rect = op.rect()
    rect.bounds_check(height, width, "裁切区域")
    new_values = [row[op.x0:op.x1] for row in values[op.y0:op.y1]]
    new_taint = [row[op.x0:op.x1] for row in taint[op.y0:op.y1]]
    return new_values, new_taint


def apply_mirror(op: MirrorOp, values: Grid, taint: Mask) -> tuple[Grid, Mask]:
    axis = op.canonical_axis()
    if axis == "horizontal":  # 左右镜像：反转每一行的列顺序
        return [row[::-1] for row in values], [row[::-1] for row in taint]
    if axis == "vertical":  # 上下镜像：反转行顺序
        return values[::-1], taint[::-1]
    if axis == "both":
        return (
            [row[::-1] for row in values[::-1]],
            [row[::-1] for row in taint[::-1]],
        )
    raise ValueError(f"未知镜像方向 {op.axis!r}")  # 理论上构造时已拦截


def _rounded_average(numerator: int, total_weight: int, rounding: str) -> int:
    if total_weight == 0:
        return 0
    if rounding == "floor":
        return numerator // total_weight
    # half_up：对非负数值即四舍五入；整数实现避免浮点误差。
    return (2 * numerator + total_weight) // (2 * total_weight)


def apply_filter(op: FilterOp, values: Grid, taint: Mask) -> tuple[Grid, Mask]:
    kernel = op.kernel
    kh, kw = len(kernel), len(kernel[0])
    anchor_y, anchor_x = op.anchors()
    height, width = len(values), len(values[0])

    out_values: Grid = [[0] * width for _ in range(height)]
    out_taint: Mask = [[False] * width for _ in range(height)]

    for y in range(height):
        for x in range(width):
            numerator = 0
            total_weight = 0
            hit_secret = False
            for ky in range(kh):
                kernel_row = kernel[ky]
                sample_row_offset = y + ky - anchor_y
                for kx in range(kw):
                    weight = kernel_row[kx]
                    if weight == 0:
                        # 零权重采样位置：既不贡献像素值，也不传递影响。
                        continue
                    sy = sample_row_offset
                    sx = x + kx - anchor_x
                    # 边界使用最近像素扩展（clamp-to-edge）。
                    if sy < 0:
                        sy = 0
                    elif sy >= height:
                        sy = height - 1
                    if sx < 0:
                        sx = 0
                    elif sx >= width:
                        sx = width - 1

                    numerator += weight * values[sy][sx]
                    total_weight += weight
                    if taint[sy][sx]:
                        hit_secret = True

            out_taint[y][x] = hit_secret
            if not op.normalize:
                out_values[y][x] = numerator
            else:
                out_values[y][x] = _rounded_average(
                    numerator, total_weight, op.rounding
                )
    return out_values, out_taint


def apply_sample(op: SampleOp, values: Grid, taint: Mask) -> tuple[Grid, Mask]:
    height, width = len(values), len(values[0])
    y_indices = list(range(op.offset_y, height, op.step_y))
    x_indices = list(range(op.offset_x, width, op.step_x))
    if not y_indices or not x_indices:
        raise ValueError(
            "隔点取样结果为空：偏移必须小于当前阵列尺寸，且步长为正"
        )
    new_values = [[values[y][x] for x in x_indices] for y in y_indices]
    new_taint = [[taint[y][x] for x in x_indices] for y in y_indices]
    return new_values, new_taint


def apply_op(op: Any, values: Grid, taint: Mask) -> tuple[Grid, Mask]:
    """对一级阵列执行单个操作，按操作类型分派。"""
    if isinstance(op, CropOp):
        return apply_crop(op, values, taint)
    if isinstance(op, MirrorOp):
        return apply_mirror(op, values, taint)
    if isinstance(op, FilterOp):
        return apply_filter(op, values, taint)
    if isinstance(op, SampleOp):
        return apply_sample(op, values, taint)
    raise TypeError(f"不支持的操作类型: {type(op)!r}")


# ---------------------------------------------------------------------------
# 遮盖范围表示
# ---------------------------------------------------------------------------

def row_spans(mask: Mask) -> list[tuple[int, int, int]]:
    """把布尔掩码压缩成每行的连续游程 ``(y, x0, x1)``（半开 ``[x0,x1)``）。"""
    spans: list[tuple[int, int, int]] = []
    for y, row in enumerate(mask):
        x = 0
        width = len(row)
        while x < width:
            if not row[x]:
                x += 1
                continue
            x0 = x
            while x < width and row[x]:
                x += 1
            spans.append((y, x0, x))
    return spans


def extract_cover_rects(mask: Mask) -> list[Rect]:
    """把遮盖掩码无损切分为互不重叠的轴对齐矩形（贪心扩展，数量不保证最少）。

    扫描到一个尚未被已提取矩形覆盖的受影响格点时，以它为种子向右、向下
    扩展出最大合法矩形（扩展要求新格点既属于掩码又未被占用）。返回的
    矩形之并恰好等于掩码，且两两不相交。
    """
    height = len(mask)
    width = len(mask[0]) if height else 0
    consumed: Mask = [[False] * width for _ in range(height)]
    rects: list[Rect] = []

    for y in range(height):
        for x in range(width):
            if not mask[y][x] or consumed[y][x]:
                continue
            y0, x0 = y, x
            y1, x1 = y + 1, x + 1  # 半开区间，初始为 1x1

            # 向右扩展：当前行带 [y0,y1) 在新列 x1 上必须全部受影响且未占用。
            while x1 < width and all(
                mask[yy][x1] and not consumed[yy][x1] for yy in range(y0, y1)
            ):
                x1 += 1
            # 向下扩展：新行 y1 在列带 [x0,x1) 上必须全部受影响且未占用。
            while y1 < height and all(
                mask[y1][xx] and not consumed[y1][xx] for xx in range(x0, x1)
            ):
                y1 += 1

            for yy in range(y0, y1):
                for xx in range(x0, x1):
                    consumed[yy][xx] = True
            rects.append(Rect(y0, x0, y1, x1))
    return rects


# ---------------------------------------------------------------------------
# 结果对象
# ---------------------------------------------------------------------------

@dataclass
class StageTrace:
    """处理链中某一级的执行痕迹，``affected_mask`` 是该级输出坐标下的影响标记。"""

    index: int
    op: str
    params: dict[str, Any]
    in_size: tuple[int, int]
    out_size: tuple[int, int]
    affected_mask: Mask

    @property
    def affected_cells(self) -> list[tuple[int, int]]:
        return [
            (y, x)
            for y, row in enumerate(self.affected_mask)
            for x, marked in enumerate(row)
            if marked
        ]

    @property
    def affected_spans(self) -> list[tuple[int, int, int]]:
        return row_spans(self.affected_mask)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "op": self.op,
            "params": self.params,
            "in_size": [self.in_size[0], self.in_size[1]],
            "out_size": [self.out_size[0], self.out_size[1]],
            "affected_mask": [row[:] for row in self.affected_mask],
            "affected_cells": self.affected_cells,
            "affected_spans": [
                {"y": y, "x0": x0, "x1": x1}
                for y, x0, x1 in self.affected_spans
            ],
        }


@dataclass
class PreviewResult:
    """预览结果：导出像素阵列 + 最终遮盖范围 + 每级追踪。"""

    height: int
    width: int
    mask_gray: int
    #: 导出用像素阵列：受影响位置已替换为 ``mask_gray``。
    pixels: Grid
    #: 替换前的最终级计算值（便于核对公开细节）。
    final_values: Grid
    #: 最终尺寸下的遮盖布尔掩码（True = 依赖过保密像素）。
    mask: Mask
    secret_regions: list[Rect]
    stages: list[StageTrace]
    cover_rects: tuple[Rect, ...] = field(default_factory=tuple)

    @property
    def cover_spans(self) -> list[tuple[int, int, int]]:
        return row_spans(self.mask)

    @property
    def covered_cells(self) -> list[tuple[int, int]]:
        return [
            (y, x) for y, row in enumerate(self.mask) for x, marked in enumerate(row) if marked
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "height": self.height,
            "width": self.width,
            "mask_gray": self.mask_gray,
            "pixels": self.pixels,
            "final_values": self.final_values,
            "mask": self.mask,
            "cover_spans": [
                {"y": y, "x0": x0, "x1": x1}
                for y, x0, x1 in self.cover_spans
            ],
            "cover_rects": [rect.to_dict() for rect in self.cover_rects],
            "covered_cells": self.covered_cells,
            "secret_regions": [rect.to_dict() for rect in self.secret_regions],
            "stages": [stage.to_dict() for stage in self.stages],
        }

    def to_json(self, *, indent: int | None = 2, ensure_ascii: bool = False) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=ensure_ascii)


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def preview_image(
    image: Any,
    secret_regions: Any,
    chain: Any = (),
    mask_gray: int = 128,
) -> PreviewResult:
    """对一张小型整数灰度图执行「保密区域跟随处理链」的预览导出。

    参数
    ----
    image:
        二维整数阵列 ``image[y][x]``。
    secret_regions:
        源坐标中的禁用/保密区域列表，每项可为 :class:`Rect`、
        ``(y0, x0, y1, x1)`` 序列或 dict（见 :meth:`Rect.coerce`）。
    chain:
        操作规格列表，元素为 :class:`CropOp`/:class:`MirrorOp`/
        :class:`FilterOp`/:class:`SampleOp` 或对应 dict；顺序即处理顺序，
        四种操作可任意交错、重复。
    mask_gray:
        最终替换受影响像素所用的固定灰阶整数，默认 128。

    返回
    ----
    :class:`PreviewResult`，包含导出像素、遮盖掩码/范围与每级影响痕迹。
    """
    values = validate_image(image)
    source_height, source_width = len(values), len(values[0])

    if not is_int(mask_gray):
        raise TypeError(f"mask_gray 必须是整数灰阶，收到 {mask_gray!r}")
    mask_gray_value = int(mask_gray)

    regions = [Rect.coerce(region) for region in secret_regions]
    for region in regions:
        region.bounds_check(source_height, source_width, "保密区域")

    operations = parse_chain(chain)

    # 初始影响掩码：源坐标中落入任一保密区域的像素。
    taint: Mask = [[False] * source_width for _ in range(source_height)]
    for region in regions:
        for y in range(region.y0, region.y1):
            for x in range(region.x0, region.x1):
                taint[y][x] = True

    stages: list[StageTrace] = []
    current_values: Grid = values
    current_taint: Mask = taint

    for index, op in enumerate(operations):
        in_size = (len(current_values), len(current_values[0]))
        current_values, current_taint = apply_op(op, current_values, current_taint)
        out_size = (len(current_values), len(current_values[0]))
        stages.append(
            StageTrace(
                index=index,
                op=op.kind,
                params=op.params(),
                in_size=in_size,
                out_size=out_size,
                affected_mask=current_taint,
            )
        )

    final_height, final_width = len(current_values), len(current_values[0])
    exported: Grid = [
        [
            mask_gray_value if current_taint[y][x] else current_values[y][x]
            for x in range(final_width)
        ]
        for y in range(final_height)
    ]
    cover_rects = tuple(extract_cover_rects(current_taint))

    return PreviewResult(
        height=final_height,
        width=final_width,
        mask_gray=mask_gray_value,
        pixels=exported,
        final_values=current_values,
        mask=current_taint,
        secret_regions=regions,
        stages=stages,
        cover_rects=cover_rects,
    )
