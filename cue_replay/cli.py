"""Command line helper: regenerate a P13 fixture and parse it as a stream.

Examples
--------
``/usr/local/bin/python3 -m cue_replay 109 17`` prints observed metrics and
the parsed cues as JSON.

``/usr/local/bin/python3 -m cue_replay 109 17 --serve --port 9013`` starts a
loopback replay server; a client sends ``START <offset>\\n`` and receives
``wire[offset:]``, which supports read-end handoff at any byte.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from .parser import StreamingCueParser
from .replay import byte_chunks, load_fixture, run_replay
from .server import ReplayServer


def build_parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="python3 -m cue_replay")
    cli.add_argument("records", type=int, nargs="?", default=109)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    cli.add_argument("--chunk", type=int, default=1,
                     help="chunk size for the streaming replay (1 = byte-at-a-time)")
    cli.add_argument("--serve", action="store_true",
                     help="serve the fixture over loopback TCP (START <offset> protocol)")
    cli.add_argument("--host", default="127.0.0.1")
    cli.add_argument("--port", type=int, default=0,
                     help="TCP port for --serve (0 = OS-assigned)")
    return cli


def serve(args: argparse.Namespace) -> int:
    wire, _events = load_fixture(args.records, args.seed)
    server = ReplayServer(wire, host=args.host, port=args.port).start()
    host, port = server.address
    print(f"cue_replay serving {len(wire)} bytes ({args.records} cues, seed "
          f"{args.seed}) on {host}:{port}", flush=True)
    print("protocol: connect, send 'START <offset>\\n', read wire[offset:] to EOF",
          flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nshutting down", flush=True)
    finally:
        server.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.serve:
        return serve(args)

    wire, events = load_fixture(args.records, args.seed)
    chunks = byte_chunks(wire) if args.chunk == 1 else (
        wire[i : i + args.chunk] for i in range(0, len(wire), args.chunk)
    )
    result = run_replay(wire, chunks, parser=StreamingCueParser(),
                        record_emission_positions=True)

    ok = len(result.cues) == len(events)
    mismatches = [
        i for i, (cue, ev) in enumerate(zip(result.cues, events))
        if not cue.matches_event(ev)
    ]
    payload = {
        "records": args.records,
        "seed": args.seed,
        "wire_bytes": len(wire),
        "oracle_events": len(events),
        "parsed_cues": len(result.cues),
        "mismatches": mismatches,
        "max_retained_bytes": result.max_retained_bytes,
        "all_match": ok and not mismatches and len(result.cues) == len(events),
        "cues": [
            {
                "ordinal": c.ordinal,
                "cue_id": c.cue_id,
                "timing": c.timing,
                "body": list(c.body),
                "start_offset": c.start_offset,
                "seal_offset": c.seal_offset,
            }
            for c in result.cues
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["all_match"] else 1


if __name__ == "__main__":
    sys.exit(main())
