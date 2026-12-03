"""JSON 规格读写与运行。

规格文件格式（所有坐标为 ``(y, x)`` 半开区间）::

    {
      "image": [[0, 1, ...], ...],
      "secret_regions": [{"y0": 0, "x0": 0, "y1": 2, "x1": 2}],
      "chain": [
        {"op": "crop", "y0": 1, "x0": 1, "y1": 5, "x1": 5},
        {"op": "mirror", "axis": "horizontal"},
        {"op": "filter", "kernel": [[1, 1, 1], [1, 1, 1], [1, 1, 1]]},
        {"op": "sample", "step": 2}
      ],
      "mask_gray": 128
    }
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .engine import PreviewResult, preview_image

SPEC_FILENAME_HINT = "grayscale-preview-spec"


def load_spec(path: str | Path) -> dict[str, Any]:
    """从 UTF-8 JSON 文件读取处理规格。"""
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("规格文件顶层必须是 JSON 对象")
    return data


def run_spec(spec: dict[str, Any]) -> PreviewResult:
    """按规格 dict 运行预览链。"""
    if not isinstance(spec, dict):
        raise TypeError("spec 必须是 dict")
    image = spec.get("image")
    if image is None:
        raise ValueError("规格缺少 image 字段（二维整数像素阵列）")
    regions = spec.get(
        "secret_regions",
        spec.get("forbidden_regions", spec.get("regions", [])),
    )
    chain = spec.get("chain", spec.get("operations", []))
    mask_gray = spec.get("mask_gray", 128)
    return preview_image(image, regions, chain, mask_gray)


def write_result(result: PreviewResult, path: str | Path) -> None:
    """把结果写成 UTF-8 JSON 文件。"""
    Path(path).write_text(result.to_json() + "\n", encoding="utf-8")
