#!/usr/bin/env python3
"""Command-line entry for the P29 streaming escaped-TSV implementation.

Usage:
    /usr/local/bin/python3 solution.py [WIRE_FILE] [--jsonl]

Reads the raw wire bytes from ``WIRE_FILE`` (or stdin when omitted) and
prints one JSON record per parsed field.  Each record preserves the global
sequence, 0-based row/column numbers, the null classification and the exact
original field text (``raw_text``) plus its base64 ``raw_b64`` form.

The streaming library itself is :mod:`stream_tsv`; ``verify.py`` exercises it
against the published ``P29.py`` reference corpus.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from stream_tsv import parse_all


def solve(wire: bytes) -> list[dict]:
    """Parse complete wire bytes into serializable field records."""
    return [field.to_dict() for field in parse_all(wire)]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Streaming P29 escaped-TSV field parser")
    parser.add_argument("wire_file", nargs="?", help="file containing raw wire bytes (default: stdin)")
    parser.add_argument("--jsonl", action="store_true", help="emit one JSON object per line")
    parser.add_argument("--summary", action="store_true", help="print a one-line summary to stderr")
    args = parser.parse_args(argv)

    if args.wire_file:
        with open(args.wire_file, "rb") as handle:
            wire = handle.read()
    else:
        wire = sys.stdin.buffer.read()

    records = solve(wire)
    if args.jsonl:
        for record in records:
            print(json.dumps(record, ensure_ascii=False))
    else:
        print(json.dumps(records, ensure_ascii=False, indent=2))

    if args.summary:
        rows = {r["row"] for r in records}
        nulls = sum(1 for r in records if r["kind"] == "null")
        empties = sum(1 for r in records if r["kind"] == "empty")
        literals = sum(1 for r in records if r["kind"] == "literal_null")
        print(
            f"fields={len(records)} rows={len(rows)} null_markers={nulls} "
            f"empty_strings={empties} literal_null_text={literals}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
