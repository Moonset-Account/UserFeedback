"""复印变换：逐代缩放、逐代精确舍入、每代整数平移。

题面要求“同一机器连过两次要逐次舍入”，因此这里绝不把两代倍率相乘后
一次性舍入；每一代都独立执行 ``round_half_up``。
"""

from __future__ import annotations

from fractions import Fraction
from typing import Sequence

from .model import CandidatePath, Offset
from .rounding import round_half_up

__all__ = ["TransformedTick", "TransformedTicks", "apply_path", "apply_steps"]


#: 变换后的刻度：(x, y, label)。坐标是整数。
TransformedTick = tuple[int, int, int | None]
TransformedTicks = tuple[TransformedTick, ...]


def apply_steps(
    x: Fraction,
    y: Fraction,
    steps: Sequence[tuple[Fraction, Fraction, Offset]],
) -> tuple[int, int]:
    """按代依次执行 ``缩放 -> half-up 舍入 -> 整数平移``。

    ``steps`` 每项为 ``(scale_x, scale_y, offset)``。返回整数坐标。
    """

    for scale_x, scale_y, offset in steps:
        x = round_half_up(x * scale_x) + offset.dx
        y = round_half_up(y * scale_y) + offset.dy
    return (int(x), int(y))


def _path_steps(path: CandidatePath) -> tuple[tuple[Fraction, Fraction, Offset], ...]:
    return tuple((m.scale_x, m.scale_y, o) for m, o in path.steps())


def apply_path(path: CandidatePath, x: Fraction, y: Fraction) -> tuple[int, int]:
    """把页内点沿路径变换到成品页坐标（未加页面裁边平移）。"""

    return apply_steps(x, y, _path_steps(path))


def transform_ticks(path: CandidatePath, ticks) -> TransformedTicks:
    """把一组 Tick 沿路径变换，保留编号。"""

    result = []
    for tick in ticks:
        tx, ty = apply_path(path, tick.x, tick.y)
        result.append((tx, ty, tick.label))
    return tuple(result)
