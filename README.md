# recording_timeline

Builds a verifiable audio timeline for a confidential hotline from
authenticated recording packets plus signed pause and end-position
control records, and exports arbitrary half-open sample ranges for
authorized preservation staff.

Everything is deterministic, offline, and uses integer sample indices.
There is no network I/O, no credential access, and no third-party
dependency.  Python 3.11.

## Coordinate model

* A **sample** is the atomic unit.  Every span is half-open `[start, end)`
  on a session's timeline, so `[0, 3)` and `[3, 6)` are adjacent with no
  shared sample.
* Each session is its own coordinate system.  Two sessions may reuse the
  same sample indices, and a pause record only explains the gaps of the
  session it was signed for.

## Timeline labels

The receiver labels every sample of a session's recorded domain `[0, end)`
with exactly one of four markers:

| Label | Meaning |
| --- | --- |
| `covered` | An accepted packet supplies the sample. |
| `pause` | The sample is inside an active, authenticated pause for this session. |
| `no_packet` | Transport loss: no packet covers the sample and no pause explains it. |
| `contradiction` | The sample lies in the coverage claimed by a sequence number that was reused with a *different* range. |

Precedence (checked per sample): `contradiction` > `pause` > `covered` >
`no_packet`.  A contested sample is never silently explained away by a
pause, and a pause where no packet exists is labelled `pause`, not
transport loss.

## Ingestion rules

* **Packet identity** is `(session, seq, start, count)`.  An exact
  retransmission is a *duplicate* and is counted once (see
  `report.duplicates`).  The opaque `payload` is audit material only and
  does not change the count.
* **Dispute**: reusing a `seq` with a different `(start, count)` retains
  *both* claims (see `report.disputed`).  The union of the claims is
  labelled `contradiction` and is never exportable.
* A packet or control record that fails authentication is retained under
  `report.rejected_packets` / `report.rejected_records` with a reason and
  never affects coverage.
* A **signed end record** bounds the domain.  With no end record the
  domain reaches the furthest accepted packet.  When signed end positions
  disagree, all are kept, the most conservative (smallest) wins, and a
  `end_position_conflict` is reported.
* Audio that arrives inside an active pause is recorded as a
  `report.pause_leaks` entry (exact overlap span) and is never exportable.

## Export rules

`export(session, start, end)` returns a manifest for any half-open window
inside the recorded domain.  Each entry carries:

* `issue` and `exportable` (only `covered` entries are exportable);
* per-packet `evidence` with the packet's original `source_span`, the
  exported `span`, and whether it was `clipped` at the window or a pause
  boundary;
* `disputed_packet_ids` / `record_ids` linking a non-covered entry back to
  the packets or signed records it depends on.

Exported `covered` spans are disjoint, lie within the requested window,
and never intersect a pause or a contradiction (enforced both by label
precedence and by subtracting the pause union at export time).  A window
outside the recorded timeline raises `ExportRefused`; malformed windows
raise `ValueError`.

## Public API

```python
from recording_timeline import (
    TimelineLedger, SessionLedger,
    Packet, SignedControlRecord, Role,
    MarkerIssue, ExportRefused, ExportManifest, TimelineReport,
    SampleConflict, UnknownSession, assert_disjoint,
    merge_spans, intersect_spans, subtract_spans, clip_spans,
)

ledger = TimelineLedger()
ledger.add_packet(Packet(session="S1", seq=1, start=0, count=20, payload="auth"))
ledger.add_control_record(
    SignedControlRecord("p1", "S1", "pause", Role.HOTLINE, pause_start=8, pause_end=12)
)
ledger.add_control_record(
    SignedControlRecord("e1", "S1", "end", Role.RECORDER, end_position=20)
)

report = ledger.report("S1")     # TimelineReport (immutable, with .to_dict())
manifest = ledger.export("S1", 5, 15)   # ExportManifest (immutable, with .to_dict())
```

Key return types:

* `PacketIngest` / `ControlIngest` — ingestion outcome; `.state` is one of
  `accepted` / `duplicate` / `disputed` / `rejected`, plus `duplicate_of`,
  `disputed`, `rejection` fields.
* `TimelineReport` — `domain`, `end_signed`, `end_position`,
  `segments` (`MarkerSegment`), `packets`, `duplicates`,
  `rejected_packets`, `rejected_records`, `disputed`, `control_conflicts`,
  `pause_records`, `pause_leaks`.
* `ExportManifest` — `window`, `domain`, `segments` (`ExportSegment`),
  and helpers `exportable_spans`, `prohibited_spans` (pause +
  contradiction), `missing_spans` (`no_packet`).

Span helpers operate on half-open integer tuples: `merge_spans`,
`intersect_spans`, `subtract_spans`, `clip_spans`, `assert_disjoint`
(raises `SampleConflict` on a shared sample).

All dataclasses validate on construction: negative or non-int indices,
`bool` masquerading as an int, empty session ids, and inverted ranges all
raise `ValueError`.

## Running the tests

```
python3 -m unittest discover -s tests -v
```

All tests use synthetic in-memory data only (deterministic `random`
seeds and hand-written cases); nothing touches real accounts, devices, or
external systems.

## CLI (optional offline helper)

```
python3 -m recording_timeline.cli --input examples/sample_session.json
python3 -m recording_timeline.cli --input examples/sample_session.json \
    --export-start 5 --export-end 25
```

The CLI reads a local JSON session description (see the module docstring
and `examples/sample_session.json`) and prints a report or manifest as
JSON.

## Verified scope

Verified by `python3 -m unittest discover -s tests -v` (80 tests, all
passing at authoring time):

* Normal timelines: contiguous coverage, gaps, end-bounded domains,
  empty domains, session isolation.
* Boundary and interleaving cases: half-open adjacency, zero-length
  pause/packet/window, pause spanning session end, packets crossing an
  export window (clipped with `source_span` vs `span`), windows spanning
  pause + gap, out-of-order arrival across two sessions.
* Duplicates and disputes: exact retransmission counted once, payload
  independence, same span on distinct sequence numbers, two- and
  three-way disputes preserved, disputed regions never exported.
* Control records: per-session pauses, unauthenticated records rejected
  and ignored, disagreeing end positions preserved, audio inside pauses
  treated as leaks and excluded from every manifest.
* Randomized invariants over 40 seeded synthetic sessions: segments
  partition the domain, exports never include pause or contradiction
  samples, every exported sample is packet-covered, disputed regions
  never exported.
* Input validation and JSON round-tripping of report and manifest.

Not implemented / out of scope: decoding audio from packets (payload is
treated as opaque authentication material), any cryptographic
authentication (callers supply the `authenticated` flags), persistence,
and concurrency.  Measured evidence is limited to the local test suite;
no external system was contacted.
