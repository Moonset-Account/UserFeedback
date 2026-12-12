#!/usr/bin/env python3
"""Local verification entry point for the P19 streaming label decoder.

Run as::

    /usr/local/bin/python3 verify.py            # full suite
    /usr/local/bin/python3 verify.py --quick    # skip the large parity sweep

It exercises ``stream_labels.py`` against the public reference generator
``P19.py`` and against hand-written edge-case wires, prints the observed
values, and exits non-zero if anything fails.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import P19  # noqa: E402  (public reference generator)
import stream_labels as SL  # noqa: E402  (project implementation)

FAILURES = []
CHECKS = 0


def check(condition, message, detail=""):
    """Record a boolean observation; raise immediately so callers can abort."""
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(f"{message}" + (f"\n    observed: {detail}" if detail else ""))


def case(name):
    """Decorator registering a test case."""

    def wrap(fn):
        CASES.append((name, fn))
        return fn

    return wrap


CASES = []


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def ref_events_for(seed: int, records: int):
    """Generate with P19 and return (wire_bytes, reference event tuples)."""
    pack = P19.brace_labels(random.Random(seed), records)
    wire = bytes(pack.data)
    ref = []
    for offset, event in pack.events:
        kind = event[0]
        value = event[1] if len(event) > 1 else None
        ref.append((offset, kind, value))
    return wire, ref


def decode_events(wire: bytes, chunk: int = 0):
    return [ev.as_tuple() for ev in SL.decode(wire, chunk_size=chunk or None)]


def first_diff(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return f"index {i}: decoded={x!r} reference={y!r}"
    if len(a) != len(b):
        return f"length {len(a)} != {len(b)}"
    return ""


# --------------------------------------------------------------------------
# reference parity
# --------------------------------------------------------------------------
@case("reference parity across seeds/record counts")
def parity_sweep():
    seeds = range(0, 25)
    records = range(0, 6)
    chunks = (0, 1, 2, 3, 5, 7, 64)
    total_events = 0
    for seed in seeds:
        for n in records:
            wire, ref = ref_events_for(seed, n)
            total_events += len(ref)
            for chunk in chunks:
                got = decode_events(wire, chunk)
                check(got == ref,
                      f"seed={seed} records={n} chunk={chunk}",
                      first_diff(got, ref))
    print(f"    seeds={len(list(seeds))} records={len(list(records))} "
          f"chunks={list(chunks)} total_reference_events={total_events}")


@case("byte-at-a-time streaming equals batch decode")
def byte_at_a_time():
    wire, ref = ref_events_for(3, 2)
    dec = SL.LabelStreamDecoder()
    got = []
    for i in range(len(wire)):
        produced = dec.feed(wire[i:i + 1])
        check(all(ev.offset == i + 1 for ev in produced),
              f"event emitted at byte {i + 1} has a stale offset",
              [ev.as_tuple() for ev in produced])
        got.extend(ev.as_tuple() for ev in produced)
    check(got == ref, "byte-at-a-time events differ from reference", first_diff(got, ref))
    check(dec.received_bytes == len(wire), "received_bytes mismatch", dec.received_bytes)
    check(not dec.truncated, "decoder reports truncation on a complete wire")
    print(f"    wire_bytes={len(wire)} events={len(got)} feeds={len(wire)}")


@case("every two-part split of the wire is consistent")
def all_two_part_splits():
    wire, ref = ref_events_for(11, 2)
    for cut in range(len(wire) + 1):
        dec = SL.LabelStreamDecoder()
        got = [ev.as_tuple() for ev in dec.feed(wire[:cut])]
        got += [ev.as_tuple() for ev in dec.feed(wire[cut:])]
        check(got == ref, f"split at {cut} changed the events", first_diff(got, ref))
    print(f"    wire_bytes={len(wire)} splits_tested={len(wire) + 1}")


@case("UTF-8 multibyte characters survive every possible byte split")
def utf8_splits():
    wire = "前言{词{词{词}}}尾{a}!{b [c] {d}}!".encode("utf-8")
    ref = decode_events(wire)
    check([v for _, k, v in ref if k == "label"] ==
          ["词{词{词}}", "a", "b [c] {d}"], "unexpected label values", ref)
    for cut in range(len(wire) + 1):
        dec = SL.LabelStreamDecoder()
        got = [ev.as_tuple() for ev in dec.feed(wire[:cut])]
        got += [ev.as_tuple() for ev in dec.feed(wire[cut:])]
        check(got == ref, f"UTF-8 split at {cut} changed the events", first_diff(got, ref))
    # explicit mid-character cuts
    for i, b in enumerate(wire):
        if b & 0xC0 == 0x80:  # continuation byte
            dec = SL.LabelStreamDecoder()
            got = [ev.as_tuple() for ev in dec.feed(wire[:i])]
            got += [ev.as_tuple() for ev in dec.feed(wire[i:])]
            check(got == ref, f"mid-character cut at {i} changed the events", first_diff(got, ref))
    print(f"    wire_bytes={len(wire)} cuts_tested={len(wire) + 1} labels={len(ref)}")


@case("random chunkings agree with the reference")
def random_chunkings():
    rng = random.Random(2026)
    for seed in range(5):
        wire, ref = ref_events_for(seed, 3)
        for _ in range(40):
            dec = SL.LabelStreamDecoder()
            got, pos = [], 0
            while pos < len(wire):
                step = rng.randint(1, 9)
                got.extend(ev.as_tuple() for ev in dec.feed(wire[pos:pos + step]))
                pos += step
            check(got == ref, f"seed={seed} random chunking mismatch", first_diff(got, ref))
    print("    5 wires x 40 random chunkings")


# --------------------------------------------------------------------------
# grammar / edge cases
# --------------------------------------------------------------------------
def wire(s: str) -> bytes:
    return s.encode("utf-8")


@case("label emitted at the outermost right brace, before the packet '!'")
def immediate_label():
    data = wire("{ab}!")
    dec = SL.LabelStreamDecoder()
    at_brace = [ev.as_tuple() for ev in dec.feed(data[:4])]
    check(at_brace == [(4, "label", "ab")], "label not readable at its closing brace", at_brace)
    after = [ev.as_tuple() for ev in dec.feed(data[4:])]
    check(after == [(5, "packet", None)], "packet event not emitted at '!'", after)
    before = [ev.as_tuple() for ev in SL.LabelStreamDecoder().feed(data[:3])]
    check(before == [], "decoder emitted an event before the label closed", before)
    print(f"    at_brace={at_brace} at_bang={after}")


@case("nested bracket pairs are kept verbatim")
def nested_pairs():
    samples = {
        "{b [c] {d}}": "b [c] {d}",
        "{(a(b)c)}": "(a(b)c)",
        "{[{}]}": "[{}]",
        "{x[y{z}w]v}": "x[y{z}w]v",
        "{a}": "a",
        "{词{词{词}}}": "词{词{词}}",
    }
    for src, expected in samples.items():
        got = decode_events(wire(src))
        check(got == [(len(wire(src)), "label", expected)],
              f"nested label {src!r} decoded incorrectly", got)
    print(f"    samples={len(samples)}")


@case("backslash escapes are dropped and the escaped char is literal")
def escapes():
    samples = {
        r"{\{end\}}": "{end}",
        r"{a\}b}": "a}b",
        r"{a\{b}": "a{b",
        r"{a\[b\]c}": "a[b]c",
        r"{a\(b\)c}": "a(b)c",
        "{a\\\\b}": "a\\b",           # wire is {a\\b}
        r"{a\!b}": "a!b",
        r"{\\}": "\\",
    }
    for src, expected in samples.items():
        data = wire(src)
        got = decode_events(data)
        check(len(got) == 1 and got[0][1] == "label" and got[0][2] == expected,
              f"escape case {src!r} expected {expected!r}", got)
        check(got[0][0] == len(data), "escape case has a wrong end offset", got)
    # a label whose whole body is one escaped backslash, followed by another label
    got = decode_events(wire(r"{\\}{x}"))
    check(got == [(4, "label", "\\"), (7, "label", "x")],
          "escaped-backslash label followed by a second label", got)
    print(f"    samples={len(samples)}")


@case("'!' inside a label is content, outside it is a packet boundary")
def bang_handling():
    got = decode_events(wire("{a!b}!c!"))
    check(got == [(5, "label", "a!b"), (6, "packet", None), (8, "packet", None)],
          "bang handling mismatch", got)
    got = decode_events(wire("!!"))
    check(got == [(1, "packet", None), (2, "packet", None)],
          "consecutive packet markers mismatch", got)
    got = decode_events(b"")
    check(got == [], "empty wire produced events", got)
    print("    ok")


@case("unterminated label is reported, not emitted")
def truncated():
    dec = SL.LabelStreamDecoder()
    got = [ev.as_tuple() for ev in dec.feed(wire("{abc"))]
    check(got == [], "truncated label was emitted", got)
    check(dec.truncated, "truncated flag not set")
    pending = dec.pending_label
    check(pending is not None and pending["text"] == "abc",
          "pending label text mismatch", pending)
    dec = SL.LabelStreamDecoder()
    dec.feed(wire("{a[b}"))
    check(dec.truncated and dec.pending_label["open_brackets"] == 1,
          "pending bracket depth mismatch", dec.pending_label)
    dec = SL.LabelStreamDecoder()
    dec.feed(wire("{a\\"))
    check(dec.truncated and dec.pending_label["escaping"] is True,
          "pending escape state mismatch", dec.pending_label)
    print(f"    pending_text={pending['text']!r}")


@case("decoder reset clears state")
def reset_behaviour():
    dec = SL.LabelStreamDecoder()
    dec.feed(wire("{a}!"))
    dec.reset()
    check(dec.events == [] and dec.received_bytes == 0 and not dec.truncated,
          "reset left state behind")
    check([ev.as_tuple() for ev in dec.feed(wire("{b}"))] == [(3, "label", "b")],
          "decoder unusable after reset")
    print("    ok")


@case("event.as_list matches the reference event shape")
def event_shape():
    pack = P19.brace_labels(random.Random(17), 1)
    ref = pack.events
    got = [ev.as_list() for ev in SL.decode(bytes(pack.data))]
    check(got == ref, "as_list shape/serialisation mismatch", first_diff(got, ref))
    check(json.loads(json.dumps(got)) == got, "events are not JSON serialisable")
    print(f"    events={len(got)}")


# --------------------------------------------------------------------------
# CLI integration
# --------------------------------------------------------------------------
@case("stream_labels.py CLI decodes a P19 wire")
def cli_integration():
    pack = P19.brace_labels(random.Random(5), 2)
    tmp = os.path.join(HERE, ".verify_wire.bin")
    with open(tmp, "wb") as fh:
        fh.write(bytes(pack.data))
    try:
        out = subprocess.run(
            [sys.executable, os.path.join(HERE, "stream_labels.py"), tmp, "--chunk", "3"],
            capture_output=True, text=True, timeout=60, cwd=HERE,
        )
        check(out.returncode == 0, "CLI exited non-zero", out.stderr.strip())
        payload = json.loads(out.stdout)
        check(payload["events"] == pack.events,
              "CLI events differ from reference", first_diff(payload["events"], pack.events))
        check(payload["truncated"] is False, "CLI reported truncation")
        print(f"    cli_events={len(payload['events'])} chunk=3")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


# --------------------------------------------------------------------------
# throughput
# --------------------------------------------------------------------------
@case("throughput on a multi-megabyte wire")
def throughput():
    unit = "词{ab}[c(d)]".encode("utf-8")
    reps = 150_000
    wire = unit * reps + b"!"
    expected_labels = reps
    start = time.perf_counter()
    events = SL.decode(wire, chunk_size=4096)
    elapsed = time.perf_counter() - start
    mb = len(wire) / (1024 * 1024)
    rate = mb / elapsed
    check(len(events) == expected_labels + 1,
          f"expected {expected_labels} labels + 1 packet", len(events))
    check(events[-1].kind == "packet", "final event is not a packet boundary")
    check(rate > 1.0, "throughput below 1 MiB/s", f"{rate:.2f} MiB/s")
    print(f"    bytes={len(wire)} events={len(events)} "
          f"elapsed={elapsed * 1000:.1f} ms throughput={rate:.2f} MiB/s")


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------
def main(argv=None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--quick", action="store_true", help="skip the large parity sweep")
    args = cli.parse_args(argv)

    selected = CASES
    if args.quick:
        selected = [(n, f) for n, f in CASES if n != "reference parity across seeds/record counts"]

    print(f"verify.py: python={sys.version.split()[0]} interpreter={sys.executable}")
    print(f"verifying stream_labels.py ({len(selected)} cases)\n")
    for name, fn in selected:
        print(f"[ RUN  ] {name}")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - report and continue
            FAILURES.append((name, exc))
            print(f"[ FAIL ] {name}: {exc}\n")
            if os.environ.get("VERIFY_TRACEBACK"):
                traceback.print_exc()
        else:
            print(f"[  OK  ] {name}\n")

    print("-" * 66)
    print(f"observations: {CHECKS} assertions across {len(selected)} cases, "
          f"{len(FAILURES)} failing case(s)")
    if FAILURES:
        print("RESULT: FAIL")
        for name, exc in FAILURES:
            print(f"  - {name}: {exc}")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
