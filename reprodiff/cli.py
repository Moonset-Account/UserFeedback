"""Command-line interface for the reproducible-build comparator.

Example::

    python -m reprodiff compare \\
        --left-pack build_a/pack.bin --right-pack build_b/pack.bin \\
        --left-catalog build_a/catalog.json --right-catalog build_b/catalog.json \\
        --fields fields.json --json

Exit codes:
    0  packages are semantically equivalent (only permitted noise)
    1  semantic differences were found
    2  usage / input error
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .catalog import load_catalog_file
from .engine import compare_packages
from .model import CompareOptions, Package
from .spec import load_layout_file

__all__ = ["build_parser", "main"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reprodiff",
        description="Compare two reproducible-build resource packages by semantic layout.",
    )
    sub = parser.add_subparsers(dest="command", required=False)

    compare = sub.add_parser("compare", help="compare two packages")
    compare.add_argument("--left-pack", required=True, help="left package binary path")
    compare.add_argument("--right-pack", required=True, help="right package binary path")
    compare.add_argument(
        "--left-catalog", required=True, help="left object catalog JSON path"
    )
    compare.add_argument(
        "--right-catalog", required=True, help="right object catalog JSON path"
    )
    compare.add_argument("--fields", required=True, help="field description JSON path")
    compare.add_argument("--left-label", default="left", help="label for the left package")
    compare.add_argument("--right-label", default="right", help="label for the right package")
    compare.add_argument("--json", action="store_true", help="emit a JSON report")
    compare.add_argument("--limit", type=int, default=None, help="max text diffs to print")
    compare.add_argument(
        "--no-check-catalog-ids", action="store_true", help="do not require matching catalog id sets"
    )
    compare.add_argument(
        "--no-check-object-size", action="store_true", help="ignore catalog object size differences"
    )
    compare.add_argument(
        "--no-check-sharing-topology",
        action="store_true",
        help="do not report shared-alias partition changes",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "command", None) != "compare":
        parser.print_help(sys.stderr)
        return 2

    try:
        left_data = Path(args.left_pack).read_bytes()
        right_data = Path(args.right_pack).read_bytes()
        left_catalog = load_catalog_file(args.left_catalog)
        right_catalog = load_catalog_file(args.right_catalog)
        layout = load_layout_file(args.fields)

        left = Package(left_data, left_catalog, label=args.left_label)
        right = Package(right_data, right_catalog, label=args.right_label)
        options = CompareOptions(
            check_catalog_ids=not args.no_check_catalog_ids,
            check_object_size=not args.no_check_object_size,
            check_sharing_topology=not args.no_check_sharing_topology,
        )
        report = compare_packages(left, right, layout, options)
    except (OSError, ValueError, json.JSONDecodeError, KeyError, TypeError) as exc:
        print(f"reprodiff: input error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.format_text(limit=args.limit))

    return 0 if report.equivalent else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
