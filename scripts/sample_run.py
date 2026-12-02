"""题面样例：连跨两层步长、最后一带不足整带高的卷积链。

链结构（两层均为步长 2，含非对称零填充与膨胀）::

    原图 17×9
      -> 第0层 3×3 卷积, stride=2, dilation=4, 填充 (top=3,bottom=0,left=1,right=1)
      -> 激活 6×2
      -> 第1层 1×1 卷积, stride=2, dilation=4, 填充 (top=3,bottom=0,left=1,right=2)
      -> 输出 5×3

临时格预算 114 下，穷举全部 16 种整数切分可验证高度 (2,2,1) 是“重复读取
原图格数最少”的唯一最优切法，最后一带只有 1 行高，不足整带高度。脚本
打印每个条带各层真正读入的全局坐标范围（含边界外按需提供的零）、峰值
账目，并逐输出对齐整图执行结果。
"""

from __future__ import annotations

import sys
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tileconv import (  # noqa: E402
    ChainSpec,
    Conv2DSpec,
    Rect,
    describe_read_ranges,
    diff_outputs,
    plan_strips,
    run_full,
    run_tiled,
)
from tileconv.planner import evaluate_strip  # noqa: E402
from tileconv import analyze_chain  # noqa: E402

INPUT_ROWS, INPUT_COLS = 17, 9
SCRATCH_BUDGET = 114
OUTPUT_ROWS, OUTPUT_COLS = 5, 3


def build_chain() -> ChainSpec:
    layer0 = Conv2DSpec(
        weights=((1, -1, 2), (0, 3, -2), (2, 1, 0)),
        stride_rows=2,
        stride_cols=2,
        dilation_rows=4,
        dilation_cols=4,
        pad_top=3,
        pad_bottom=0,
        pad_left=1,
        pad_right=1,
        bias=1,
        clip_min=-20,
        clip_max=20,
    )
    layer1 = Conv2DSpec(
        weights=((1,),),
        stride_rows=2,
        stride_cols=2,
        dilation_rows=4,
        dilation_cols=4,
        pad_top=3,
        pad_bottom=0,
        pad_left=1,
        pad_right=2,
        bias=-2,
        clip_min=-20,
        clip_max=20,
    )
    return ChainSpec(
        input_rows=INPUT_ROWS,
        input_cols=INPUT_COLS,
        layers=(layer0, layer1),
    )


def build_image() -> dict[tuple[int, int], int]:
    return {
        (r, c): (r * INPUT_COLS + c) % 11 - 5
        for r in range(INPUT_ROWS)
        for c in range(INPUT_COLS)
    }


def _partitions(n: int):
    for cuts in range(n):
        for combo in combinations(range(1, n), cuts):
            bounds = (0,) + combo + (n,)
            yield tuple(bounds[i + 1] - bounds[i] for i in range(len(bounds) - 1))


def enumerate_partitions(chain: ChainSpec) -> list[tuple[tuple[int, ...], int, int]]:
    """穷举输出 5 行的全部整数切分，返回 (高度序列, 峰值, 原图读取面积和)。"""
    analyses = analyze_chain(chain)
    out_rows, out_cols = analyses[-1].output_rows, analyses[-1].output_cols
    table: list[tuple[tuple[int, ...], int, int]] = []
    for heights in _partitions(out_rows):
        strips = []
        start = 0
        for height in heights:
            rect = Rect(start, 0, start + height, out_cols)
            strips.append(evaluate_strip(analyses, chain, len(strips), rect))
            start += height
        peak = max(s.peak_pair_cells for s in strips)
        image_total = sum(s.image_read_cells for s in strips)
        table.append((heights, peak, image_total))
    return sorted(table, key=lambda item: (item[2], len(item[0]), item[0]))


def main() -> int:
    chain = build_chain()
    image = build_image()

    reference = run_full(chain, image)
    plan = plan_strips(chain, SCRATCH_BUDGET)
    result = run_tiled(chain, image, SCRATCH_BUDGET, plan=plan)

    print("=== 链结构 ===")
    print(f"原图 {INPUT_ROWS}×{INPUT_COLS}，两层 stride=2，末层输出 "
          f"{OUTPUT_ROWS}×{OUTPUT_COLS}")
    print(f"临时格预算：{SCRATCH_BUDGET}")
    print()

    print("=== 全部整数切分穷举（按原图读取面积升序）===")
    for heights, peak, image_total in enumerate_partitions(chain):
        flag = "  <= 预算内" if peak <= SCRATCH_BUDGET else ""
        print(f"高度 {heights}: 峰值 {peak:3d} 格, 原图读取 {image_total:3d} 格{flag}")
    print()

    print("=== 规划结果 ===")
    print(f"选中条带高度序列：{plan.strip_heights}"
          f"（最后一带高 {plan.strip_heights[-1]}，不足整带高）")
    print(f"各条带峰值（相邻层稠密工作矩形对）："
          f"{[s.peak_pair_cells for s in plan.strips]}")
    print(f"原图读取面积之和：{plan.image_read_total}，"
          f"并集：{plan.image_read_union}，"
          f"重复读取原图格数：{plan.repeated_image_reads}")
    print()

    for strip in plan.strips:
        out = strip.output_rect
        print(
            f"--- 条带 {strip.index}：输出行[{out.top},{out.bottom}) "
            f"× 列[{out.left},{out.right})，峰值 {strip.peak_pair_cells} 格 ---"
        )
        for line in describe_read_ranges(strip):
            print(line)
    print()

    print("=== 逐输出对齐整图执行 ===")
    mismatches = diff_outputs(reference, result.output)
    for row in range(OUTPUT_ROWS):
        values = [reference[(row, col)] for col in range(OUTPUT_COLS)]
        print(f"输出行 {row}: {values}")
    total = OUTPUT_ROWS * OUTPUT_COLS
    print(f"不一致点数：{len(mismatches)}（共 {total} 个输出）")
    if mismatches:
        for item in mismatches:
            print("MISMATCH", item)
        return 1
    print(f"{total}/{total} 个输出全部对齐。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
