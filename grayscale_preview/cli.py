"""命令行入口：``python -m grayscale_preview SPEC.json [-o OUT.json]``。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .spec import load_spec, run_spec, write_result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grayscale_preview",
        description="灰度图预览器：让源坐标保密区域的影响跟随裁切/镜像/滤波/隔点取样链，"
        "导出固定灰阶遮盖后的像素阵列与遮盖范围。",
    )
    parser.add_argument("spec", help="JSON 规格文件路径（image/secret_regions/chain）")
    parser.add_argument(
        "-o",
        "--output",
        help="结果 JSON 输出路径；省略时输出到标准输出",
    )
    parser.add_argument(
        "--mask-gray",
        type=int,
        default=None,
        help="覆盖规格中的 mask_gray（受影响像素替换的固定灰阶）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    spec = load_spec(args.spec)
    if args.mask_gray is not None:
        spec["mask_gray"] = args.mask_gray

    result = run_spec(spec)
    text = result.to_json() + "\n"

    if args.output:
        write_result(result, Path(args.output))
        print(f"已写出预览结果：{args.output}（最终尺寸 {result.height}x{result.width}，"
              f"遮盖 {len(result.covered_cells)} 格）", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
