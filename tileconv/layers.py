"""单层二维整数卷积（互相关）参数。

本实现采用深度学习中常见的互相关定义，所有输入、权重、偏置和中间激活
均为 Python 整数，逐点截断也是整数到整数的饱和截断::

    z[y, x] = bias + sum_{ky, kx} weight[ky][kx]
                                 * input_padded[y*s_row - p_top  + ky*d_row,
                                                x*s_col - p_left + kx*d_col]
    out[y, x] = min(clip_max, max(clip_min, z))      # 配置了截断时

非对称零填充由四个独立的填充量描述：``pad_top``、``pad_bottom``、
``pad_left``、``pad_right``，允许为 0。填充区与越界位置一律按零读取，
不需要任何存储。
"""

from __future__ import annotations

from dataclasses import dataclass

from tileconv.errors import SpecError
from tileconv.geometry import Rect


@dataclass(frozen=True, slots=True)
class Conv2DSpec:
    """二维整数卷积层的全部参数。

    权重 ``weights`` 按 ``weights[ky][kx]`` 索引，形状为
    ``kernel_rows × kernel_cols``；偏置 ``bias`` 为单个整数。
    若 ``clip_min``/``clip_max`` 为 ``None`` 则该层不做逐点截断，
    否则每个输出先卷积再饱和截断到闭区间 ``[clip_min, clip_max]``。
    """

    weights: tuple[tuple[int, ...], ...]
    stride_rows: int
    stride_cols: int
    dilation_rows: int
    dilation_cols: int
    pad_top: int
    pad_bottom: int
    pad_left: int
    pad_right: int
    bias: int = 0
    clip_min: int | None = None
    clip_max: int | None = None

    def __post_init__(self) -> None:
        if not self.weights or not self.weights[0]:
            raise SpecError("卷积核必须至少有 1 行 1 列")
        width = len(self.weights[0])
        for row in self.weights:
            if len(row) != width:
                raise SpecError("卷积核各行长度必须一致")
        for name, value in (
            ("stride_rows", self.stride_rows),
            ("stride_cols", self.stride_cols),
            ("dilation_rows", self.dilation_rows),
            ("dilation_cols", self.dilation_cols),
        ):
            if value <= 0:
                raise SpecError(f"{name} 必须为正整数，收到 {value}")
        for name, value in (
            ("pad_top", self.pad_top),
            ("pad_bottom", self.pad_bottom),
            ("pad_left", self.pad_left),
            ("pad_right", self.pad_right),
        ):
            if value < 0:
                raise SpecError(f"{name} 不能为负，收到 {value}")
        if (self.clip_min is None) != (self.clip_max is None):
            raise SpecError("clip_min 与 clip_max 必须同时给出或同时省略")
        if self.clip_min is not None and self.clip_min > self.clip_max:
            raise SpecError("clip_min 不能大于 clip_max")

    # ---- 核形状 ----
    @property
    def kernel_rows(self) -> int:
        return len(self.weights)

    @property
    def kernel_cols(self) -> int:
        return len(self.weights[0])

    @property
    def effective_kernel_rows(self) -> int:
        """膨胀后核在行方向覆盖的格数：``(k-1)*d + 1``。"""
        return (self.kernel_rows - 1) * self.dilation_rows + 1

    @property
    def effective_kernel_cols(self) -> int:
        return (self.kernel_cols - 1) * self.dilation_cols + 1

    # ---- 输出尺寸与输出坐标范围 ----
    def output_size(self, input_rows: int, input_cols: int) -> tuple[int, int]:
        """给定输入激活尺寸，计算本层输出的 ``(行数, 列数)``。"""
        padded_rows = input_rows + self.pad_top + self.pad_bottom
        padded_cols = input_cols + self.pad_left + self.pad_right
        if padded_rows < self.effective_kernel_rows:
            raise SpecError(
                f"行方向填充后画布 {padded_rows} 小于膨胀核 "
                f"{self.effective_kernel_rows}，无法放置任何输出"
            )
        if padded_cols < self.effective_kernel_cols:
            raise SpecError(
                f"列方向填充后画布 {padded_cols} 小于膨胀核 "
                f"{self.effective_kernel_cols}，无法放置任何输出"
            )
        out_rows = (padded_rows - self.effective_kernel_rows) // self.stride_rows + 1
        out_cols = (padded_cols - self.effective_kernel_cols) // self.stride_cols + 1
        return out_rows, out_cols

    def output_rect(self, input_rows: int, input_cols: int) -> Rect:
        out_rows, out_cols = self.output_size(input_rows, input_cols)
        return Rect(0, 0, out_rows, out_cols)

    # ---- 精确坐标推回 ----
    def input_read_rect(self, output_rect: Rect) -> Rect:
        """把本层一块输出矩形精确推回它真正要读的输入全局坐标。

        输出位置 ``y`` 读取的输入行范围为
        ``[s_row*y - p_top, s_row*y - p_top + (k_row-1)*d_row + 1)``，
        列同理。对输出矩形取并集即得到单一稠密矩形；该矩形可能越出
        输入激活网格，越界部分由调用方裁剪并按零提供。
        """
        if output_rect.is_empty:
            return Rect(0, 0, 0, 0)
        top = self.stride_rows * output_rect.top - self.pad_top
        left = self.stride_cols * output_rect.left - self.pad_left
        last_y = output_rect.bottom - 1
        last_x = output_rect.right - 1
        bottom = (
            self.stride_rows * last_y
            - self.pad_top
            + self.effective_kernel_rows
        )
        right = (
            self.stride_cols * last_x
            - self.pad_left
            + self.effective_kernel_cols
        )
        return Rect(top, left, bottom, right)

    # ---- 单点卷积计算 ----
    def clip_value(self, value: int) -> int:
        if self.clip_min is not None:
            if value < self.clip_min:
                return self.clip_min
            if value > self.clip_max:  # type: ignore[operator]
                return self.clip_max  # type: ignore[return-value]
        return value
