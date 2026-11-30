"""Command-line interface: answer preservation questions for a case file.

Examples
--------
# Earliest transfer for every item as of a moment
python3 -m preservation.cli case.json --at 2026-03-01T00:00:00Z

# One item, with the full justification
python3 -m preservation.cli case.json --at 2026-03-01T00:00:00Z --item copy --explain

# The changing answer over time
python3 -m preservation.cli case.json --item copy --timeline

# Verify a past verdict still recomputes identically
python3 -m preservation.cli case.json --at 2026-03-01T00:00:00Z --item copy --verify
"""

from __future__ import annotations

import argparse
import json
import sys

from .engine import Engine
from .errors import PreservationError
from .loader import load_corpus_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="preservation", description=__doc__)
    parser.add_argument("case", help="path to a JSON case file")
    parser.add_argument("--at", help="observation instant (ISO-8601, e.g. 2026-03-01T00:00:00Z)")
    parser.add_argument("--item", help="restrict to one item id")
    parser.add_argument("--explain", action="store_true", help="print human-readable justification")
    parser.add_argument("--timeline", action="store_true", help="print the verdict at every change point")
    parser.add_argument("--verify", action="store_true", help="assert the verdict recomputes from its past")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus_file(args.case)
        engine = Engine(corpus)
        if args.timeline:
            if not args.item:
                parser.error("--timeline requires --item")
            payload = [v.to_dict() for v in engine.timeline(args.item)]
            print(json.dumps(payload, indent=2))
            return 0
        verdicts = engine.verdicts(args.at)
        if args.item:
            if args.item not in verdicts:
                parser.error(f"item {args.item!r} is not in the case")
            selected = [verdicts[args.item]]
        else:
            selected = list(verdicts.values())
        if args.verify:
            for item_id in ([args.item] if args.item else list(corpus.documents)):
                engine.assert_recomputable(item_id, args.at)
        if args.explain:
            for verdict in selected:
                print(verdict.explain())
                print()
        else:
            print(json.dumps([v.to_dict() for v in selected], indent=2))
        return 0
    except PreservationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
