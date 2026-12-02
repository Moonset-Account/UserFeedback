"""卷积链的整体描述与坐标分析。

卷积链由若干 :class:`~tileconv.layers.Conv2DSpec` 顺序组成，第 0 层读取
原图，第 ``l`` 层的输出网格就是第 ``l+1`` 层的输入网格。每层激活都处在
自己的全局坐标网格 ``[0, H_l) × [0, W_l)`` 中。
"""

from __future__ import annotations

from dataclasses import dataclass

from tileconv.errors import SpecError
from tileconv.geometry import EMPTY, Rect, clip_rect
from tileconv.layers import Conv2DSpec


@dataclass(frozen=True, slots=True)
class ChainSpec:
    """二维整数卷积链：原图尺寸 + 有序的卷积层参数。"""

    input_rows: int
    input_cols: int
    layers: tuple[Conv2DSpec, ...]

    def __post_init__(self) -> None:
        if self.input_rows <= 0 or self.input_cols <= 0:
            raise SpecError("原图行数和列数必须为正整数")
        if not self.layers:
            raise SpecError("卷积链至少需要一层")

    @property
    def depth(self) -> int:
        return len(self.layers)


@dataclass(frozen=True, slots=True)
class LayerAnalysis:
    """单层在链中的网格尺寸信息。"""

    index: int
    spec: Conv2DSpec
    input_rows: int
    input_cols: int
    output_rows: int
    output_cols: int


def analyze_chain(chain: ChainSpec) -> tuple[LayerAnalysis, ...]:
    """顺序推导每层的输入/输出网格尺寸。"""
    analyses: list[LayerAnalysis] = []
    in_rows, in_cols = chain.input_rows, chain.input_cols
    for index, spec in enumerate(chain.layers):
        out_rows, out_cols = spec.output_size(in_rows, in_cols)
        analyses.append(
            LayerAnalysis(index, spec, in_rows, in_cols, out_rows, out_cols)
        )
        in_rows, in_cols = out_rows, out_cols
    return tuple(analyses)


def grid_dims(analyses: tuple[LayerAnalysis, ...]) -> tuple[tuple[int, int], ...]:
    """返回链中全部驻留网格的尺寸，长度为 ``层数 + 1``。

    第 0 个是原图网格，第 ``l`` 个（``l >= 1``）是第 ``l-1`` 层的输出网格。
    """
    dims = [(a.input_rows, a.input_cols) for a in analyses]
    last = analyses[-1]
    dims.append((last.output_rows, last.output_cols))
    return tuple(dims)


def back_project(
    analyses: tuple[LayerAnalysis, ...], output_rect: Rect
) -> tuple[list[Rect], list[Rect]]:
    """把末层一块输出矩形精确推回各层真正要读的全局坐标。

    返回两个等长列表（长度 ``层数 + 1``）：

    * ``read_rects[l]``：第 ``l`` 层输入侧的原始读取矩形，可能越出本层
      激活网格（越界部分执行时按零提供）；``read_rects[-1]`` 即给定的
      末层输出矩形本身；
    * ``stored_rects[l]``：把 ``read_rects[l]`` 裁剪到本层激活网格后的
      稠密工作矩形，其面积就是真正需要驻留临时空间的格数。
    """
    depth = len(analyses)
    read_rects: list[Rect] = [EMPTY] * (depth + 1)
    stored_rects: list[Rect] = [EMPTY] * (depth + 1)
    dims = grid_dims(analyses)

    read_rects[depth] = output_rect
    for layer_index in range(depth - 1, -1, -1):
        read_rects[layer_index] = analyses[layer_index].spec.input_read_rect(
            read_rects[layer_index + 1]
        )

    for layer_index, (rows, cols) in enumerate(dims):
        stored_rects[layer_index] = clip_rect(read_rects[layer_index], rows, cols)
    return read_rects, stored_rects


def peak_pair_cells(stored_rects: list[Rect]) -> int:
    """相邻两层稠密工作矩形同时驻留的峰值格数。

    条带执行时第 ``l`` 层的输入工作矩形与第 ``l+1`` 层的输出工作矩形
    同时驻留，峰值取所有相邻层对之和的最大值；末层输出也算一对
    （最后一个卷积层的输入 + 输出）。
    """
    if len(stored_rects) < 2:  # 链至少一层，正常不会触发
        raise SpecError("卷积链至少需要一层")
    peak = 0
    for layer_index in range(len(stored_rects) - 1):
        pair = stored_rects[layer_index].area + stored_rects[layer_index + 1].area
        if pair > peak:
            peak = pair
    return peak
