"""灰度图预览器：保密标记沿处理链跟随取样过程。

公开 API 见 :mod:`grayscale_preview`。所有坐标均为 ``(y, x)``（行、列），
矩形采用半开区间 ``[y0, y1) x [x0, x1)``，与 ``image[y][x]`` 一致。
"""

from __future__ import annotations

from .engine import (
    PreviewResult,
    StageTrace,
    apply_op,
    extract_cover_rects,
    preview_image,
    row_spans,
)
from .model import (
    CropOp,
    FilterOp,
    MirrorOp,
    Rect,
    SampleOp,
    parse_chain,
    parse_operation,
)
from .spec import load_spec, run_spec
from .cli import main

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "Rect",
    "CropOp",
    "MirrorOp",
    "FilterOp",
    "SampleOp",
    "PreviewResult",
    "StageTrace",
    "preview_image",
    "process_preview",
    "build_preview",
    "apply_op",
    "row_spans",
    "extract_cover_rects",
    "parse_operation",
    "parse_chain",
    "load_spec",
    "run_spec",
    "main",
]

# 语义别名，方便以不同命名习惯调用同一个入口。
process_preview = preview_image
build_preview = preview_image
