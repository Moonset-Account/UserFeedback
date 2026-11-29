"""Command-line entry point: ``python3 -m isolation_check CONFIG.json``.

The command only reads a local JSON declaration and prints the derived
coverage, page permissions, and conflicts.  It performs no mapping and
contacts no device or network.
"""

from __future__ import annotations

import argparse
import json
import sys

from .checker import check_platform, revoke_window
from .model import IsolationInputError, PlatformConfig


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m isolation_check",
        description="Statically check declared device physical-memory windows.",
    )
    parser.add_argument("config", help="path to a local platform JSON file")
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the full report as JSON instead of text",
    )
    parser.add_argument(
        "--revoke",
        metavar="WINDOW",
        help="review revoking this device window before exiting",
    )
    parser.add_argument(
        "--pages",
        metavar="LIST",
        help="comma-separated page indexes to revoke (default: every mapped page)",
    )
    return parser


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        config = PlatformConfig.from_json_file(args.config)
        if args.revoke:
            pages = None
            if args.pages:
                try:
                    pages = [int(item) for item in args.pages.split(",") if item]
                except ValueError:
                    raise IsolationInputError("--pages must be comma-separated integers")
            result = revoke_window(config, args.revoke, pages=pages)
            if args.json:
                print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
            else:
                print("== before ==")
                print(result.before.render_text())
                print("\n== revocation ==")
                print("window=%s pages=%s" % (
                    result.window,
                    "all" if result.revoked_pages is None else list(result.revoked_pages),
                ))
                for change in result.page_changes:
                    print(
                        "page %d: %s -> %s (lost=%s, unmapped=%s)"
                        % (
                            change.index,
                            change.before_effective_flags,
                            change.after_effective_flags,
                            change.lost_flags,
                            change.became_unmapped,
                        )
                    )
                print("\n== after ==")
                print(result.after.render_text())
            return 0 if result.is_isolated_after else 1

        report = check_platform(config)
        if args.json:
            print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
        else:
            print(report.render_text())
        return 0 if report.is_isolated else 1
    except (IsolationInputError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
