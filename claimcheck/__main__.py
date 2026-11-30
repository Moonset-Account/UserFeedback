"""Command line entry point: audit a local JSON case file.

Usage::

    python3 -m claimcheck path/to/case.json [claims.json] [--pretty]

The case file is the mapping accepted by :func:`claimcheck.parse_case`; it may
contain a ``claims`` list, or claims may be in a second file.  Output is JSON on
stdout.  Exit status is 0 on a clean audit, 1 when the input is malformed.
No file outside the paths given is read, and nothing is written.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .core import StructureError, check_claims, parse_case


def _load(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="claimcheck",
        description="Audit claim eligibility for a cloakroom custody handover.",
    )
    parser.add_argument("case_file", help="JSON file with the custody case")
    parser.add_argument(
        "claims_file",
        nargs="?",
        help="optional JSON file with the claims list (otherwise read from the case)",
    )
    parser.add_argument(
        "--pretty", action="store_true", help="indent the JSON output"
    )
    args = parser.parse_args(argv)

    try:
        data = _load(args.case_file)
        if args.claims_file:
            claim_data = _load(args.claims_file)
            if isinstance(claim_data, dict):
                claim_data = claim_data.get("claims", claim_data.get("events", []))
            if not isinstance(claim_data, list):
                raise StructureError("corrupt_record", "claims file must be a list")
            data = dict(data)
            data["claims"] = claim_data
        case = parse_case(data)
        claims = data.get("claims", [])
        result = check_claims(case, claims)
    except StructureError as error:
        sys.stderr.write(f"invalid case: {error}\n")
        return 1
    except (OSError, json.JSONDecodeError) as error:
        sys.stderr.write(f"cannot read case: {error}\n")
        return 1

    payload = result.to_dict()
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2 if args.pretty else None,
              sort_keys=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
