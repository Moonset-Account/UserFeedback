#!/usr/local/bin/python3
"""Local verification entry point for the subtitle glyph-event task.

Run from the project root:

    /usr/local/bin/python3 verify.py

It exercises the project implementation (``glyph_events.py``) against the
public reference material (``P23.py``), replays every wire through a range of
byte splits that cross UTF-8 sequences, combining marks and ZWJ, and runs the
unit-test suite.  Observed values are printed; the exit status is non-zero if
any check fails.
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import subprocess
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
sys.path.insert(0, ROOT)

import glyph_events as ge  # noqa: E402


def load_reference():
    spec = importlib.util.spec_from_file_location("P23", os.path.join(ROOT, "P23.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P23 = load_reference()

CHECKS = []


def check(name):
    def register(fn):
        CHECKS.append((name, fn))
        return fn

    return register


def reference(seed: int, n: int):
    pack = P23.text_clusters(random.Random(seed), n)
    return bytes(pack.data), pack.events


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

@check("reference generator parity")
def check_generator_parity():
    """Our record builder must reproduce P23.py byte-for-byte and event-for-event."""
    observations = []
    for seed, n in ((17, 4), (0, 1), (1, 3), (42, 7), (2026, 2)):
        wire, events = reference(seed, n)
        mine_wire, mine_events = ge.build_records(random.Random(seed), n)
        if (wire, events) != (mine_wire, mine_events):
            raise AssertionError(f"generator mismatch at seed={seed} n={n}")
        observations.append(f"seed={seed} n={n} bytes={len(wire)} events={len(events)}")
    return observations


@check("event stream parity on reference wires")
def check_event_parity():
    """Segmenting the reference wire must reproduce the reference event list."""
    observations = []
    for seed in (0, 1, 2, 17, 42, 99, 1234, 2026):
        for n in (1, 2, 3, 5, 8):
            wire, expected = reference(seed, n)
            got = ge.decode_wire(wire)
            if got != expected:
                first = next(
                    (i for i, (a, b) in enumerate(zip(got, expected)) if a != b),
                    min(len(got), len(expected)),
                )
                raise AssertionError(
                    f"event mismatch seed={seed} n={n} at index {first}: "
                    f"got={got[first:first + 1]} want={expected[first:first + 1]}"
                )
            observations.append(f"seed={seed} n={n}: {len(got)} events match")
    return observations[:4] + [f"... {len(observations)} scenarios matched"]


@check("utf-8 / mark / zwj split invariance")
def check_split_invariance():
    """Every byte split -- including mid-codepoint, mid-mark, mid-ZWJ -- is safe."""
    observations = []
    total_splits = 0
    for seed, n in ((17, 2), (0, 2), (42, 3), (5, 1)):
        wire, expected = reference(seed, n)
        for cut in range(len(wire) + 1):
            stream = ge.GlyphStream(keep_events=True)
            stream.feed(wire[:cut])
            stream.feed(wire[cut:])
            stream.finish()
            if stream.events != expected:
                raise AssertionError(f"split at byte {cut} changed events (seed={seed})")
            total_splits += 1
        for size in range(1, 10):
            got = ge.decode_wire(wire, chunk_size=size)
            if got != expected:
                raise AssertionError(f"chunk size {size} changed events (seed={seed})")
            total_splits += 1
        # One byte at a time.
        stream = ge.GlyphStream(keep_events=True)
        for i in range(len(wire)):
            stream.feed(wire[i:i + 1])
        stream.finish()
        if stream.events != expected:
            raise AssertionError(f"single-byte feeding changed events (seed={seed})")
        observations.append(
            f"seed={seed} n={n}: {len(wire)} bytes, {len(expected)} events, "
            f"{len(wire) + 1} two-way splits + 1..9-byte chunks stable"
        )
    return observations + [f"total split scenarios: {total_splits}"]


@check("event timing (previous glyph visible when next base completes)")
def check_timing():
    """No event may appear before the bytes it depends on have arrived."""
    observations = []

    stream = ge.GlyphStream()
    if stream.feed("a".encode()) != []:
        raise AssertionError("event emitted for a lone base")
    if stream.feed("́".encode()) != []:
        raise AssertionError("event emitted while only marks followed")
    nxt = "字".encode()
    if stream.feed(nxt[:1]) != [] or stream.feed(nxt[1:2]) != []:
        raise AssertionError("event emitted before the next base's bytes completed")
    got = stream.feed(nxt[2:])
    if got != [[6, ["cluster", "á"]]]:
        raise AssertionError(f"unexpected event when next base completed: {got}")
    observations.append('a+U+0301 then 字: events {} until byte 6, then {}'.format(
        [], got))

    stream = ge.GlyphStream()
    stream.feed("👩".encode())
    if stream.feed("‍".encode()) != []:
        raise AssertionError("event emitted right after ZWJ")
    if stream.feed("🏫".encode()) != []:
        raise AssertionError("event emitted before the next independent base")
    got = stream.feed("x".encode())
    if got != [[12, ["cluster", "👩‍🏫"]]]:
        raise AssertionError(f"unexpected event after ZWJ sequence: {got}")
    observations.append(f"👩+ZWJ+🏫 then x at byte 12: {got}")

    stream = ge.GlyphStream()
    stream.feed("á".encode())
    got = stream.feed(b"|")
    if got != [[4, ["cluster", "á"]], [4, ["end"]]]:
        raise AssertionError(f"unexpected bar termination: {got}")
    observations.append(f"a+U+0301 then bar at byte 4: {got}")
    return observations


@check("boundary cases")
def check_boundaries():
    cases = [
        (b"", []),
        (b"|", [[1, ["end"]]]),
        (b"a||b|", [[2, ["cluster", "a"]], [2, ["end"]],
                    [3, ["end"]], [5, ["cluster", "b"]], [5, ["end"]]]),
        ("́a".encode(), [[3, ["cluster", "́"]]]),
    ]
    observations = []
    for wire, expected in cases:
        got = ge.decode_wire(wire)
        if got != expected:
            raise AssertionError(f"wire {wire!r}: got {got}, want {expected}")
        observations.append(f"{wire!r} -> {got}")

    stream = ge.GlyphStream()
    stream.feed("字".encode()[:2])
    if stream.pending_bytes != 2:
        raise AssertionError("incomplete UTF-8 sequence not buffered")
    try:
        stream.finish()
    except UnicodeDecodeError:
        observations.append("truncated UTF-8 rejected at finish()")
    else:
        raise AssertionError("truncated UTF-8 accepted")

    wire, _ = reference(17, 2)
    stream = ge.GlyphStream(keep_wire=True)
    stream.feed(wire[:7])
    stream.feed(wire[7:])
    stream.finish()
    if stream.wire != wire:
        raise AssertionError("wire echo differs from input")
    observations.append("wire echo is byte-exact")
    return observations


@check("CLI parity (gen / decode / --stream)")
def check_cli():
    observations = []
    ref = subprocess.run([PY, os.path.join(ROOT, "P23.py"), "4", "17"],
                         capture_output=True, check=True)
    mine = subprocess.run([PY, os.path.join(ROOT, "glyph_events.py"), "4", "17"],
                          capture_output=True, check=True)
    if ref.stdout != mine.stdout:
        raise AssertionError("gen CLI output differs from P23.py")
    observations.append(f"gen 4 17: {len(ref.stdout)} bytes identical")

    payload = json.loads(ref.stdout)
    tmp = os.path.join(ROOT, ".verify_wire.json")
    try:
        with open(tmp, "wb") as fh:
            fh.write(ref.stdout)
        dec = subprocess.run([PY, os.path.join(ROOT, "glyph_events.py"),
                              "decode", tmp], capture_output=True, check=True)
        if json.loads(dec.stdout) != payload:
            raise AssertionError("decode CLI output differs from reference")
        observations.append(f"decode: {len(payload['events'])} events identical")

        stream = subprocess.run(
            [PY, os.path.join(ROOT, "glyph_events.py"), "decode", tmp,
             "--stream", "--chunk", "3"],
            capture_output=True, check=True)
        streamed = [json.loads(line) for line in stream.stdout.decode().splitlines()]
        if streamed != payload["events"]:
            raise AssertionError("--stream output differs from reference events")
        observations.append(f"--stream --chunk 3: {len(streamed)} events identical")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return observations


@check("unit test suite")
def check_unit_tests():
    proc = subprocess.run(
        [PY, "-m", "unittest", "discover", "-s", os.path.join(ROOT, "tests"),
         "-t", ROOT],
        capture_output=True, text=True, cwd=ROOT)
    tail = proc.stderr.strip().splitlines()
    summary = "\n".join(tail[-3:]) if tail else "(no output)"
    if proc.returncode != 0:
        raise AssertionError("unit tests failed:\n" + proc.stderr[-4000:])
    return summary.splitlines()


@check("reference example (P23.py default: 4 records, seed 17)")
def check_example():
    wire, events = reference(17, 4)
    got = ge.decode_wire(wire)
    if got != events:
        raise AssertionError("default example mismatch")
    first_record_end = next(i for i, (_, ev) in enumerate(events) if ev[0] == "end")
    return [
        f"wire: {len(wire)} bytes, {len(events)} events",
        f"event[0]  = {events[0]}",
        f"event[1]  = {events[1]}",
        f"event[{first_record_end}] = {events[first_record_end]} (first |)",
    ]


def main() -> int:
    failures = 0
    for name, fn in CHECKS:
        print(f"[ .. ] {name}")
        try:
            observations = fn()
        except Exception as exc:  # noqa: BLE001 - report every failure
            failures += 1
            print(f"[FAIL] {name}: {exc}")
            traceback.print_exc(limit=3)
            print()
            continue
        print(f"[ OK ] {name}")
        for line in observations:
            for sub in str(line).splitlines():
                print(f"       {sub}")
        print()

    total = len(CHECKS)
    print(f"RESULT: {total - failures}/{total} checks passed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
