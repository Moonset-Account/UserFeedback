#!/usr/bin/env python3
"""本地合成数据演示：保密标记如何跟随 裁切→镜像→带权滤波→隔点取样。

运行：``python3 demo_preview.py``（仅使用标准库与本工作区的 grayscale_preview 包）。
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grayscale_preview import (  # noqa: E402
    CropOp,
    FilterOp,
    MirrorOp,
    Rect,
    SampleOp,
    preview_image,
)

MASK_GRAY = 128


def print_grid(title, grid, cell_width=4):
    print(f"\n{title}")
    for row in grid:
        print("  " + "".join(f"{value:>{cell_width}d}" for value in row))


def print_mark_map(title, image, regions):
    print(f"\n{title}（■=源坐标保密像素，·=公开像素）")
    secret = [[False] * len(image[0]) for _ in image]
    for region in regions:
        for y in range(region.y0, region.y1):
            for x in range(region.x0, region.x1):
                secret[y][x] = True
    for y, row in enumerate(secret):
        print(f"  y={y:<2d} " + "  ".join("■" if marked else "·" for marked in row))


def main() -> int:
    # 1) 小型合成灰度图：像素值 10*y+x，便于手工核对。
    image = [[10 * y + x for x in range(6)] for y in range(6)]
    regions = [Rect(0, 0, 2, 2)]  # 源坐标左上 2x2 为禁用/保密区域

    chain = [
        CropOp(1, 1, 5, 5),                                   # 裁切到 4x4
        MirrorOp("horizontal"),                               # 左右镜像
        FilterOp([[1, 1, 1], [1, 1, 1], [1, 1, 1]]),          # 3x3 等权均值
        SampleOp(step_y=2, step_x=2),                         # 隔点取样（索引 0,2）
    ]

    print("=" * 72)
    print("灰度图预览器演示：保密标记沿处理链传播并在导出时固定灰阶遮盖")
    print("=" * 72)
    print_mark_map("原图与源坐标保密区域", image, regions)

    result = preview_image(image, regions, chain, mask_gray=MASK_GRAY)

    print("\n各处理级影响标记（坐标均为该级输出坐标）：")
    for stage in result.stages:
        print(
            f"  [{stage.index}] {stage.op:<7s} {stage.in_size} -> {stage.out_size} "
            f"受影响格点 {len(stage.affected_cells)} 个: {stage.affected_cells}"
        )

    print_grid("最终导出像素阵列（受影响位置已替换为固定灰阶 128）", result.pixels)

    print("\n最终遮盖掩码（X=遮盖，.=公开）：")
    for row in result.mask:
        print("  " + "  ".join("X" if marked else "." for marked in row))

    print(f"\n遮盖范围（行游程 [y, x0, x1)）: {result.cover_spans}")
    print("遮盖矩形（半开）: " + ", ".join(str(r) for r in result.cover_rects))

    # 2) 题面不变量：保密部分全部换值后，公开像素与遮盖范围必须一致。
    changed = [row[:] for row in image]
    for region in regions:
        for y in range(region.y0, region.y1):
            for x in range(region.x0, region.x1):
                changed[y][x] = 900 + 13 * y + 7 * x
    result_changed = preview_image(changed, regions, chain, mask_gray=MASK_GRAY)

    same_pixels = result.pixels == result_changed.pixels
    same_mask = result.mask == result_changed.mask
    same_ranges = result.cover_spans == result_changed.cover_spans
    print("\n保密区全部换值后的一致性核对：")
    print(f"  导出像素阵列一致 : {'PASS' if same_pixels else 'FAIL'}")
    print(f"  遮盖掩码一致     : {'PASS' if same_mask else 'FAIL'}")
    print(f"  遮盖范围一致     : {'PASS' if same_ranges else 'FAIL'}")
    marker = result.pixels[1][0]  # 未受影响的公开细节格
    print(f"  公开区域细节保留 : 最终 (1,0) 公开像素值 = {marker}（非灰阶 {MASK_GRAY}）")

    ok = same_pixels and same_mask and same_ranges
    print("\n演示结论:", "全部符合题面要求" if ok else "存在不一致，请检查")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
