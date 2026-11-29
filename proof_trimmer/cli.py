"""Command-line entry point for the acceptance-proof trimmer.

    python3 -m proof_trimmer --graph GRAPH.json --version VERSION --ceiling LEVEL

Prints the result as JSON.  Exit status:

* ``0`` -- a feasible closure was found;
* ``3`` -- the version has no feasible exportable closure; the JSON on stdout
  describes the uncovered checks and the blocking references;
* ``2`` -- the input or arguments were invalid.

With ``--verify`` the selection is re-audited against the graph before printing,
and any inconsistency is a hard failure.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .disclosure import DISCLOSURE_ORDER
from .loader import load_graph
from .model import TrimmingError
from .solver import trim, verify_result

EXIT_OK = 0
EXIT_INVALID = 2
EXIT_INFEASIBLE = 3


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="proof_trimmer",
        description=(
            "Select the minimum-size exportable closure of proof packages "
            "that demonstrates a version's acceptance checks."
        ),
    )
    parser.add_argument("--graph", required=True, help="path to the proof graph JSON")
    parser.add_argument(
        "--version", required=True, help="version id to demonstrate"
    )
    parser.add_argument(
        "--ceiling",
        required=True,
        choices=list(DISCLOSURE_ORDER),
        help="furthest disclosure level allowed to leave the organisation",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="re-audit the selection against the graph before printing",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        graph = load_graph(args.graph)
        result = trim(graph, args.version, args.ceiling)
        if args.verify and result.feasible:
            verify_result(graph, args.version, result)
    except TrimmingError as exc:
        json.dump({"error": str(exc)}, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return EXIT_INVALID

    json.dump(result.as_dict(), sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return EXIT_OK if result.feasible else EXIT_INFEASIBLE


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
