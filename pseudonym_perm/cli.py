"""Command line interface:

* ``python3 -m pseudonym_perm table [--format markdown|csv] [--out PATH]``
      print/regenerate the small-domain verifiable table.
* ``python3 -m pseudonym_perm encode --versions FILE --version VID --number N``
* ``python3 -m pseudonym_perm decode --versions FILE --version VID --number N``

The encode/decode subcommands load a local versions JSON file produced by
:meth:`PseudonymLibrary.save`.  All processing is offline and uses synthetic
or local data only.
"""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from .errors import PseudonymError
from .table import render_csv, render_markdown
from .versioning import PseudonymLibrary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m pseudonym_perm",
        description="带版本的可逆假名编号置换库（四轮等半 Feistel + HMAC-SHA256 + 循环游走）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    table_cmd = sub.add_parser("table", help="输出小域可复核正反向表")
    table_cmd.add_argument(
        "--format", choices=("markdown", "csv"), default="markdown",
        help="输出格式（默认 markdown）",
    )
    table_cmd.add_argument("--out", default=None, help="写入文件而不是标准输出")

    for name, help_text in (("encode", "把真实许可号编码为假名编号"),
                            ("decode", "把假名编号还原为真实许可号")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--versions", required=True, help="版本库 JSON 文件路径")
        cmd.add_argument("--version", required=True, help="版本号（旧导出按记录中的版本复原）")
        cmd.add_argument("--number", required=True, type=int, help="整数编号")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "table":
            text = render_markdown() if args.format == "markdown" else render_csv()
            if args.out:
                with open(args.out, "w", encoding="utf-8") as handle:
                    handle.write(text)
                print(f"已写入 {args.out}（{args.format}，{len(text)} 字符）")
            else:
                sys.stdout.write(text)
            return 0

        library = PseudonymLibrary.load(args.versions)
        if args.command == "encode":
            result = library.encode(args.version, args.number)
        else:
            result = library.decode(args.version, args.number)
        print(result)
        return 0

    except PseudonymError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
