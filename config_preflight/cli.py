"""Command-line entry point: ``python -m config_preflight --spec spec.json``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import ConfigPreflightError
from .io import load_spec_dict
from .preflight import preflight


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="config_preflight",
        description="Exact unit-aware configuration release preflight evaluator.",
    )
    parser.add_argument("--spec", required=True, help="path to the JSON configuration spec")
    parser.add_argument(
        "--output",
        help="write the JSON report to this path instead of stdout",
    )
    parser.add_argument(
        "--max-switch-combinations",
        type=int,
        default=None,
        help="optional safety limit on enumerated Boolean switch combinations",
    )
    parser.add_argument("--indent", type=int, default=2, help="JSON indentation")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        spec = load_spec_dict(Path(args.spec))
        report = preflight(spec, max_switch_combinations=args.max_switch_combinations)
        text = report.to_json(indent=args.indent)
        if args.output:
            Path(args.output).write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
    except (ConfigPreflightError, json.JSONDecodeError, OSError) as exc:
        print(f"config_preflight: error: {exc}", file=sys.stderr)
        return 1

    return 0 if report.approved else 3


if __name__ == "__main__":
    raise SystemExit(main())
