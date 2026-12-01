"""Load a scenario document, replay it, and render observations as JSON.

Document format::

    {
      "session": {...},          # Session constructor spec
      "events": [ {...}, ... ]   # ordered event list, numbered from 1
    }

Every observation is emitted on one JSON line so the output can be diffed or
streamed.  The CLI reads ``-`` (stdin) or a path, and never touches the network
or the real process table.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Iterable, List, Mapping, Optional, TextIO

from .model import Session, SpecError


def _reject_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise SpecError(f"duplicate key {key!r} in JSON object")
        seen[key] = value
    return seen


def load_document(source: TextIO | str) -> Dict[str, Any]:
    """Parse a scenario document from a JSON string or a file object."""
    if hasattr(source, "read"):
        raw = source.read()
    else:
        raw = source
    try:
        document = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise SpecError(f"invalid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise SpecError("scenario document must be a JSON object")
    return document


def replay_document(document: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Replay a parsed scenario document and return all observations."""
    if not isinstance(document, Mapping):
        raise SpecError("scenario document must be an object")
    unknown = set(document) - {"session", "events", "about"}
    if unknown:
        raise SpecError(f"unknown top-level keys: {sorted(unknown)}")
    if "session" not in document:
        raise SpecError("scenario document needs a 'session' object")
    if "events" not in document:
        raise SpecError("scenario document needs an 'events' list")

    session = Session(document["session"])
    events = document["events"]
    if not isinstance(events, list):
        raise SpecError("'events' must be a list")
    return session.run(events)


def replay(document_or_json: Mapping[str, Any] | str) -> List[Dict[str, Any]]:
    """Replay either a parsed document mapping or raw JSON text."""
    if isinstance(document_or_json, str):
        return replay_document(load_document(document_or_json))
    return replay_document(document_or_json)


def render(observations: Iterable[Mapping[str, Any]],
           stream: TextIO) -> None:
    for observation in observations:
        stream.write(json.dumps(observation, sort_keys=True) + "\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m jobctl",
        description="Replay a virtual job-control scenario.",
    )
    parser.add_argument(
        "scenario",
        nargs="?",
        default="-",
        help="path to a scenario JSON document, or '-' for stdin",
    )
    args = parser.parse_args(argv)

    try:
        if args.scenario == "-":
            document = load_document(sys.stdin)
        else:
            with open(args.scenario, "r", encoding="utf-8") as handle:
                document = load_document(handle)
        observations = replay_document(document)
    except (SpecError, OSError) as exc:
        sys.stderr.write(f"jobctl: {exc}\n")
        return 2

    render(observations, sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
