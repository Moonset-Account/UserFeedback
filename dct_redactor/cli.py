"""命令行入口（仅用标准库，建议以 ``python3 -I -m dct_redactor.cli`` 运行）。

请求 JSON 示例::

    {
      "width": 16, "height": 16,
      "quant_table": [16, 16, ... 共 64 个],
      "coeff_grids": [[[..8 个..], ... 共 8 行..], ... 共 256 块..],
      "rotation": 1,
      "crop": {"x0": 0, "y0": 1, "x1": 16, "y1": 15},
      "masks": [{"x0": 2, "y0": 3, "x1": 6, "y1": 7}],
      "gray": 0
    }
"""

from __future__ import annotations

import argparse
import json
import os
import sys

# 支持 ``python3 -I path/to/cli.py`` 直接执行：把包的父目录补进 sys.path。
# 以 ``-m dct_redactor.cli`` 运行时该路径已存在，加入操作是幂等的。
_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from dataclasses import asdict

from dct_redactor.geometry import CropRect, MaskRect, ReleaseRequest
from dct_redactor.package import parse_package
from dct_redactor.publisher import publish


def _request_from_json(obj: dict) -> ReleaseRequest:
    width = int(obj["width"])
    height = int(obj["height"])
    bpr = width // 8
    grids = tuple(
        tuple(tuple(int(v) for v in row) for row in block)
        for block in obj["coeff_grids"]
    )
    qt = tuple(int(v) for v in obj["quant_table"])
    c = obj["crop"]
    crop = CropRect(int(c["x0"]), int(c["y0"]), int(c["x1"]), int(c["y1"]))
    masks = tuple(
        MaskRect(int(m["x0"]), int(m["y0"]), int(m["x1"]), int(m["y1"]))
        for m in obj.get("masks", [])
    )
    return ReleaseRequest(
        coeff_grids=grids,
        quant_table=qt,
        rotation=int(obj.get("rotation", 0)),
        crop=crop,
        masks=masks,
        gray=int(obj.get("gray", 0)),
        blocks_per_row=bpr,
    )


def _cmd_publish(args: argparse.Namespace) -> int:
    with open(args.request, "r", encoding="utf-8") as f:
        obj = json.load(f)
    req = _request_from_json(obj)
    data = publish(req)
    with open(args.output, "wb") as f:
        f.write(data)
    print(f"已写出 {len(data)} 字节到 {args.output}")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    with open(args.package, "rb") as f:
        data = f.read()
    pkg = parse_package(data)
    summary = {
        "source_width": pkg.source_width,
        "source_height": pkg.source_height,
        "rotation": pkg.rotation,
        "crop": asdict(pkg.crop),
        "masks": [asdict(m) for m in pkg.masks],
        "gray": pkg.gray,
        "public_width": pkg.public_width,
        "public_height": pkg.public_height,
        "block_count": len(pkg.entries),
        "kept": sum(1 for e in pkg.entries if e.kept),
        "reencoded": sum(1 for e in pkg.entries if not e.kept),
        "source_indices": [e.source_index for e in pkg.entries],
    }
    json.dump(summary, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="灰度 DCT 打码发布器")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pub = sub.add_parser("publish", help="读取 JSON 请求并发布系数包")
    p_pub.add_argument("request", help="JSON 请求文件路径")
    p_pub.add_argument("output", help="输出封包路径")
    p_pub.set_defaults(func=_cmd_publish)

    p_insp = sub.add_parser("inspect", help="检查系数包目录与显示变换")
    p_insp.add_argument("package", help="系数包路径")
    p_insp.set_defaults(func=_cmd_inspect)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
