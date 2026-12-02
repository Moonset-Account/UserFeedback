"""命令行入口：python -m supplychain.cli 输入.json [-o 输出.json]"""

from __future__ import annotations

import argparse
import json
import sys

from .audit import audit_media
from .model import ModelError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="软件供应链安装介质条款准入审核"
    )
    parser.add_argument("input", help="符合 README 约定的输入 JSON 文件（- 表示标准输入）")
    parser.add_argument("-o", "--output", help="结果 JSON 输出路径（默认标准输出）")
    args = parser.parse_args(argv)

    try:
        if args.input == "-":
            data = json.load(sys.stdin)
        else:
            with open(args.input, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        result = audit_media(data)
    except (ModelError, json.JSONDecodeError, OSError) as exc:
        print(f"审核失败: {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.write("\n")
    else:
        print(payload)
    return 0 if result.releasable else 1


if __name__ == "__main__":
    raise SystemExit(main())
