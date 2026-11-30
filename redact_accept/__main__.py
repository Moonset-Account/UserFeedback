"""Command line entry point: ``python -m redact_accept <dataset.json>``."""

from __future__ import annotations

import argparse
import json
import sys

from .engine import evaluate
from .model import SchemaError, load_json_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="redact_accept",
        description="Evaluate a redaction acceptance dataset and print a JSON report.",
    )
    parser.add_argument("dataset", help="path to a dataset JSON file")
    parser.add_argument(
        "--indent",
        type=int,
        default=2,
        help="JSON indentation for the report (default: 2)",
    )
    args = parser.parse_args(argv)

    try:
        scene = load_json_file(args.dataset)
    except SchemaError as exc:
        print(f"invalid dataset: {exc}", file=sys.stderr)
        return 2

    report = evaluate(scene)
    json.dump(report.to_dict(), sys.stdout, indent=args.indent, sort_keys=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
