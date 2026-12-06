"""Small offline CLI for feeding a ledger from a JSON description.

The CLI is a convenience wrapper over the public API; the library itself is
the primary interface.  It never reads credentials, never touches the
network, and only processes a local JSON document supplied by the caller.

Input schema (all keys optional except ``session``)::

    {
      "session": "S1",
      "packets": [
        {"seq": 1, "start": 0, "count": 20, "payload": "..."},
        ...
      ],
      "controls": [
        {"record_id": "p1", "kind": "pause", "role": "hotline",
         "pause_start": 8, "pause_end": 12, "authenticated": true},
        {"record_id": "e1", "kind": "end", "role": "recorder",
         "end_position": 30}
      ]
    }

Optional top-level ``export`` with ``{"start": ..., "end": ...}`` requests a
manifest.  Output is JSON on stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict

from .model import Packet, Role, SignedControlRecord
from .store import SessionLedger

_ROLE = {role.value: role for role in Role}
_KIND_ROLES = {"pause", "end"}


def _build_ledger(document: Dict[str, Any]) -> SessionLedger:
    session = document.get("session")
    if not isinstance(session, str) or not session:
        raise SystemExit("input must contain a non-empty 'session' string")
    ledger = SessionLedger(session)
    for raw in document.get("packets", []):
        ledger.add_packet(
            Packet(
                session=session,
                seq=raw["seq"],
                start=raw["start"],
                count=raw["count"],
                payload=raw.get("payload", ""),
                authenticated=raw.get("authenticated", True),
            )
        )
    for raw in document.get("controls", []):
        kind = raw["kind"]
        if kind not in _KIND_ROLES:
            raise SystemExit(f"control kind must be one of {sorted(_KIND_ROLES)}")
        role_name = raw.get("role", "recorder")
        if role_name not in _ROLE:
            raise SystemExit(f"unknown role {role_name!r}")
        ledger.add_control_record(
            SignedControlRecord(
                record_id=raw["record_id"],
                session=session,
                kind=kind,
                role=_ROLE[role_name],
                pause_start=raw.get("pause_start"),
                pause_end=raw.get("pause_end"),
                end_position=raw.get("end_position"),
                reason=raw.get("reason", ""),
                authenticated=raw.get("authenticated", True),
            )
        )
    return ledger


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--input",
        required=True,
        help="path to the local JSON session description",
    )
    parser.add_argument(
        "--export-start", type=int, default=None,
        help="half-open export window start (requires --export-end)",
    )
    parser.add_argument(
        "--export-end", type=int, default=None,
        help="half-open export window end (requires --export-start)",
    )
    args = parser.parse_args(argv)

    with open(args.input, "r", encoding="utf-8") as handle:
        document = json.load(handle)

    ledger = _build_ledger(document)

    if (args.export_start is None) != (args.export_end is None):
        raise SystemExit("--export-start and --export-end must be given together")

    if args.export_start is not None:
        payload = ledger.export(args.export_start, args.export_end).to_dict()
    else:
        payload = ledger.report().to_dict()

    json.dump(payload, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
