"""Command line entry point: merge a JSON merge-request file offline.

Input is a single JSON object::

    {
      "interval": [start_period, end_period],
      "aliases": {"old-name": "owner-name"},
      "lateness": 0,
      "settle_until": null,
      "strict": true,
      "groups": [
        {
          "name": "probe-A",
          "boot_generations": [{"boot_epoch": 1, "epoch_base": 100}],
          "links": [
            {
              "link_id": "line-A",
              "packets": [{"period_seq": 0, "t_mono": 0.0}],
              "live_from": 100,
              "live_until": 105,
              "completeness": "complete"
            }
          ]
        }
      ]
    }

The output is the same structure produced by ``MergeResult.to_dict()``.  No
network access, no third-party packages.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict

from .model import MergeInputError, merge_probe_groups

_TOP_LEVEL_KEYS = {
    "groups",
    "interval",
    "aliases",
    "lateness",
    "settle_until",
    "strict",
}


def _load_request(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise MergeInputError("the request file must contain a JSON object")
    unknown = set(payload) - _TOP_LEVEL_KEYS
    if unknown:
        raise MergeInputError(f"unknown top-level keys: {sorted(unknown)}")
    if "groups" not in payload:
        raise MergeInputError("the request file is missing 'groups'")
    return payload


def run(request: Dict[str, Any]) -> Dict[str, Any]:
    groups = request.get("groups", ())
    interval = request.get("interval")
    if not isinstance(interval, (list, tuple)) or len(interval) != 2:
        raise MergeInputError("the request must provide 'interval': [start, end]")
    kwargs = {}
    for key in ("aliases", "lateness", "settle_until", "strict"):
        if key in request and request[key] is not None:
            kwargs[key] = request[key]
    result = merge_probe_groups(groups, interval=tuple(interval), **kwargs)
    return result.to_dict()


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(
        prog="keepalive_merge",
        description="Offline merge of duplicated keepalive delivery across redundant links.",
    )
    parser.add_argument("request", help="path to the JSON merge-request file")
    parser.add_argument(
        "-o", "--output", help="write the JSON report here instead of stdout"
    )
    parser.add_argument(
        "--indent", type=int, default=2, help="JSON indentation (default 2)"
    )
    args = parser.parse_args(argv)

    try:
        report = run(_load_request(args.request))
    except (MergeInputError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    text = json.dumps(report, indent=args.indent, sort_keys=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
