#!/usr/bin/env python3
"""Local verification entry for the sparse acoustic track decoder.

Run:  /usr/local/bin/python3 verify.py

Checks the project implementation (solution.TrackDecoder) against the
public reference material (P05.py) on the 109-record acquisition dataset
(462 segment / track-end events), and prints observed metrics.  Exits
non-zero if any check fails.
"""

import random
import sys

import P05
from solution import TrackDecoder

RECORDS = 109          # acquisition groups, per the problem statement
EXPECTED_EVENTS = 462  # segment + track-end events in the full replay
SEED = 17              # reference generator default
SNAPSHOT_BUDGET = 96   # max bytes of recovery data handed to the next reader

failures = []


def check(name, ok, detail=""):
    status = "PASS" if ok else "FAIL"
    line = "[%s] %s%s" % (status, name, (" — " + detail) if detail else "")
    print(line)
    if not ok:
        failures.append(name)


def fmt_mismatch(got, exp, limit=3):
    out = []
    for i, (g, e) in enumerate(zip(got, exp)):
        if g != e:
            out.append("first diff at #%d: got %r want %r" % (i, g, e))
            break
    if len(got) != len(exp):
        out.append("event count: got %d want %d" % (len(got), len(exp)))
    return "; ".join(out[:limit])


def main():
    ref = P05.runs_and_gaps(random.Random(SEED), RECORDS)
    wire = bytes(ref.data)
    expected = [list(ev) for ev in ref.events]

    print("dataset: records=%d seed=%d wire_bytes=%d events=%d"
          % (RECORDS, SEED, len(wire), len(expected)))
    check("dataset shape", len(expected) == EXPECTED_EVENTS,
          "events=%d expected=%d" % (len(expected), EXPECTED_EVENTS))
    n_zero_runs = sum(1 for _, e in expected
                      if e[0] == "run" and e[3] == 0)
    n_gaps = sum(1 for _, e in expected if e[0] == "gap")
    print("observed: zero-value runs=%d gaps=%d ends=%d"
          % (n_zero_runs, n_gaps,
             sum(1 for _, e in expected if e[0] == "end")))

    # 1. Whole-stream replay in a single block.
    dec = TrackDecoder()
    got = dec.feed(wire)
    check("full replay (single block)", got == expected,
          fmt_mismatch(got, expected))

    # 2. Byte-at-a-time feed: every segment is visible in the block that
    #    completes it, and consumed input is released (pending <= 3).
    dec = TrackDecoder()
    got = []
    max_pending = 0
    visible_ok = True
    for i, b in enumerate(wire):
        evs = dec.feed(bytes([b]))
        # events completed by this byte must be exactly those whose
        # stream position is i+1 — no earlier (duplicate), no later (lag)
        want_here = [e for e in expected if e[0] == i + 1]
        if evs != want_here:
            visible_ok = False
            break
        got.extend(evs)
        max_pending = max(max_pending, len(dec.pending))
    check("per-byte feed matches full replay", got == expected,
          fmt_mismatch(got, expected))
    check("segment visible in its completing block", visible_ok)
    check("old input released (pending <= 3)", max_pending <= 3,
          "max pending observed = %d bytes" % max_pending)

    # 3. Migration at every split point, including mid-header splits:
    #    the first segment recovered by the next reader must carry its own
    #    start offset, events must not repeat, snapshot <= 96 bytes.
    max_snap = 0
    bad_split = None
    for s in range(len(wire) + 1):
        d1 = TrackDecoder()
        ev1 = d1.feed(wire[:s])
        snap = d1.snapshot()
        max_snap = max(max_snap, len(snap))
        d2 = TrackDecoder.restore(snap)
        ev2 = d2.feed(wire[s:])
        if ev1 + ev2 != expected:
            bad_split = s
            break
    check("migration at every split (%d points)" % (len(wire) + 1),
          bad_split is None,
          "" if bad_split is None else "first failing split at byte %d"
          % bad_split)
    check("snapshot within 96-byte budget", max_snap <= SNAPSHOT_BUDGET,
          "max snapshot observed = %d bytes" % max_snap)
    print("observed: max snapshot = %d bytes over %d splits"
          % (max_snap, len(wire) + 1))

    # 4. Random chunking with repeated mid-stream migrations.
    rng = random.Random(20261212)
    ok = True
    for trial in range(200):
        dec = TrackDecoder()
        got = []
        i = 0
        while i < len(wire):
            step = rng.randrange(1, 40)
            got.extend(dec.feed(wire[i:i + step]))
            i += step
            if rng.random() < 0.3:  # migrate the connection here
                dec = TrackDecoder.restore(dec.snapshot())
        got.extend(dec.feed(b""))
        if got != expected:
            ok = False
            break
    check("random chunks + repeated migrations (200 trials)", ok)

    # 5. Zero-value run vs gap bookkeeping across a migration placed
    #    inside a record header (the alternating zero/missing case).
    tricky = None
    ok = True
    for idx, (pos, e) in enumerate(expected):
        if e[0] in ("run", "gap"):
            for s in (pos - 1, pos - 2, pos - 3):  # split inside the header
                if s < 0:
                    continue
                d1 = TrackDecoder()
                ev1 = d1.feed(wire[:s])
                d2 = TrackDecoder.restore(d1.snapshot())
                ev2 = d2.feed(wire[s:])
                if ev1 + ev2 != expected:
                    ok = False
                    tricky = (idx, s)
                    break
        if not ok:
            break
    check("mid-header migration keeps segment start/type", ok,
          "" if ok else "event %r split %r" % tricky)

    print("-" * 60)
    if failures:
        print("FAILED: %d check(s): %s" % (len(failures), ", ".join(failures)))
        return 1
    print("ALL CHECKS PASSED: %d events verified over %d wire bytes"
          % (len(expected), len(wire)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
