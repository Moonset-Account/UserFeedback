"""Parse synthetic problem fixtures.

Two accepted forms (both are *synthetic local data*, never fetched):

1. JSON::

       {
         "tapes": 4,
         "read_only": [2],
         "runs": [
           {"tape": 0, "size": 12, "records": [[1, 1], [4, 2], [7, 3]]},
           ...
         ]
       }

   ``size`` is optional and defaults to ``len(records)``.  Records are
   ``[key, seq]``; the seq values are the global original input numbers and
   must be unique.

2. Plain text, one run per line::

       tape size seq,seq,seq
       0    12   1,4,7

   Keys are the numbers before each ``:`` and the original input number after
   it, e.g. ``1:1,4:2,7:3``.  Keeping seq explicit is what lets the verifier
   detect duplicated records after a crash.

The parser is deliberately strict: it never sorts or repairs a run, so a
fixture that claims to be sorted but is not will be rejected downstream.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .model import Record, Segment


@dataclass(frozen=True)
class Fixture:
    tape_count: int
    read_only: tuple[int, ...]
    segments: tuple[Segment, ...]

    @property
    def total_bytes(self) -> int:
        return sum(s.size for s in self.segments)


def parse_records(items: Iterable[Iterable]) -> tuple[Record, ...]:
    out: list[Record] = []
    for item in items:
        pair = list(item)
        if len(pair) != 2:
            raise ValueError("record must be [key, seq], got %r" % (pair,))
        key, seq = pair
        out.append(Record(key=key, seq=int(seq)))
    return tuple(out)


def load_json(path: str | Path) -> Fixture:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return from_mapping(data)


def from_mapping(data: dict) -> Fixture:
    tape_count = int(data.get("tapes", 0))
    if tape_count <= 0:
        raise ValueError("fixture must declare positive 'tapes'")
    read_only = tuple(int(t) for t in data.get("read_only", ()))
    runs = data.get("runs")
    if not isinstance(runs, list) or not runs:
        raise ValueError("fixture must declare a non-empty 'runs' list")
    segments: list[Segment] = []
    per_tape: dict[int, int] = {}
    for entry in runs:
        tape = int(entry["tape"])
        records = parse_records(entry["records"])
        if not records:
            raise ValueError("empty run not allowed")
        position = per_tape.get(tape, 0)
        per_tape[tape] = position + 1
        size = int(entry.get("size", len(records)))
        segments.append(
            Segment(
                tape=tape,
                position=int(entry.get("position", position)),
                size=size,
                records=records,
                uid=str(entry.get("uid", "t%dp%d" % (tape, position))),
            )
        )
    return Fixture(tape_count=tape_count, read_only=read_only, segments=tuple(segments))


def load_text(path: str | Path) -> Fixture:
    text = Path(path).read_text(encoding="utf-8")
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    if not lines:
        raise ValueError("empty fixture")
    header = lines[0].split()
    if header[:1] == ["tapes"]:
        # "tapes 4 [read_only 2,3]"
        tape_count = int(header[1])
        read_only: tuple[int, ...] = ()
        if len(header) >= 4 and header[2] == "read_only":
            read_only = tuple(int(x) for x in header[3].split(",") if x != "")
        body = lines[1:]
    else:
        tape_count = 4
        read_only = ()
        body = lines
    segments: list[Segment] = []
    per_tape: dict[int, int] = {}
    for line in body:
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError("bad run line: %r" % (line,))
        tape = int(parts[0])
        rest = parts[1].split()
        if not rest:
            raise ValueError("bad run line: %r" % (line,))
        size = int(rest[0]) if not rest[0].count(":") and len(rest) > 1 else None
        spec = rest[1] if size is not None else rest[0]
        records: list[Record] = []
        for token in spec.split(","):
            token = token.strip()
            if not token:
                continue
            if ":" not in token:
                raise ValueError("record needs key:seq, got %r" % (token,))
            key, seq = token.rsplit(":", 1)
            records.append(Record(key=int(key), seq=int(seq)))
        if size is None:
            size = len(records)
        position = per_tape.get(tape, 0)
        per_tape[tape] = position + 1
        segments.append(
            Segment(
                tape=tape,
                position=position,
                size=size,
                records=tuple(records),
            )
        )
    if not segments:
        raise ValueError("fixture has no runs")
    return Fixture(tape_count=tape_count, read_only=read_only, segments=tuple(segments))


def load(path: str | Path) -> Fixture:
    path = Path(path)
    if path.suffix.lower() == ".json":
        return load_json(path)
    return load_text(path)
