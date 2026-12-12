#!/usr/bin/env python3
"""Local verification entry for the P29 streaming TSV task.

Invocation (as specified by the task)::

    /usr/local/bin/python3 verify.py

What it does:
  1. Loads the project implementation ``stream_tsv.py`` / ``solution.py`` and
     the test suite under ``tests/`` and runs every test (the suite itself
     drives the preserved reference ``P29.py`` both in-process and as a
     real ``P29.py 109 17`` subprocess).
  2. Independently re-runs the published reference as a subprocess, parses the
     109-row / 545-field wire with the project implementation, and measures
     the task's operating metrics:
       - column numbers / null type / raw text for all 545 fields vs events;
       - exact readability step of every field under single-byte access;
       - reader-handoff correctness at every one of the 2787 byte cuts,
         including cuts inside backslash escapes and UTF-8 Chinese chars;
       - maximum transferable lane state in bytes (budget: 96);
       - exactly-once sequence continuity and old-block release.
  3. Prints the observed values.  Any failed check or test makes the process
     exit non-zero.

Only the Python standard library is required.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import platform
import subprocess
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import stream_tsv as st  # noqa: E402

P29_PATH = os.path.join(ROOT, "P29.py")
TEST_PATH = os.path.join(ROOT, "tests", "test_stream_tsv.py")

RECORDS = 109
SEED = 17
EXPECTED_FIELDS = RECORDS * 5
STATE_BUDGET = st.MAX_LANE_STATE_BYTES  # 96


class Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures: list[str] = []
        self.metrics: dict[str, object] = {}

    def line(self, text: str = "") -> None:
        self.lines.append(text)
        print(text)

    def check(self, condition: bool, label: str, observed: object = "") -> bool:
        status = "PASS" if condition else "FAIL"
        self.line(f"  [{status}] {label}" + (f" — observed={observed!r}" if observed != "" else ""))
        if not condition:
            self.failures.append(f"{label} (observed={observed!r})")
        return condition

    def metric(self, name: str, value: object) -> None:
        self.metrics[name] = value
        self.line(f"  METRIC {name}={value}")


def load_test_module():
    spec = importlib.util.spec_from_file_location("p29_verification_tests", TEST_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load test module from {TEST_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_test_suite(report: Report) -> bool:
    report.line()
    report.line("=" * 78)
    report.line("STEP 1/2 — project test suite (tests/test_stream_tsv.py)")
    report.line("=" * 78)
    test_mod = load_test_module()
    suite = unittest.TestLoader().loadTestsFromModule(test_mod)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
    elapsed = time.perf_counter() - started
    report.line(f"  suite: run={result.testsRun} failures={len(result.failures)} "
                f"errors={len(result.errors)} elapsed={elapsed:.2f}s")
    return result.wasSuccessful(), test_mod


def collect_observations(report: Report, test_mod) -> bool:
    report.line()
    report.line("=" * 78)
    report.line("STEP 2/2 — real P29 reference run + observed operating metrics")
    report.line("=" * 78)
    ok = True

    # --- Environment / preserved material --------------------------------
    report.metric("python_executable", sys.executable)
    report.metric("python_version", platform.python_version())
    report.metric("platform", platform.platform())
    report.metric("workspace_root", ROOT)
    report.check(os.path.isfile(P29_PATH), "P29.py reference material preserved", P29_PATH)
    report.check(os.path.isfile(os.path.join(ROOT, "stream_tsv.py")),
                 "project implementation present", "stream_tsv.py")
    report.check(os.path.isfile(os.path.join(ROOT, "solution.py")),
                 "CLI entry present", "solution.py")

    # --- Real subprocess run of the published generator ------------------
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, P29_PATH, str(RECORDS), str(SEED)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    ref_elapsed_ms = (time.perf_counter() - t0) * 1000.0
    report.check(proc.returncode == 0, "`python P29.py 109 17` exits 0",
                 f"rc={proc.returncode}")
    if proc.returncode != 0:
        report.line(proc.stderr)
        return False

    ref = json.loads(proc.stdout)
    wire = base64.b64decode(ref["wire_base64"])
    ref_events = ref["events"]
    report.metric("p29_command", f"P29.py {RECORDS} {SEED}")
    report.metric("p29_run_elapsed_ms", round(ref_elapsed_ms, 2))
    report.metric("wire_bytes", len(wire))
    report.metric("reference_field_events", len(ref_events))
    ok &= report.check(len(wire) == 2786, "wire length for 109x5 seed17", len(wire))
    ok &= report.check(len(ref_events) == EXPECTED_FIELDS,
                       "reference events = 109 rows * 5 fields = 545",
                       len(ref_events))
    ok &= report.check(wire == test_mod.WIRE,
                       "subprocess wire equals in-process P29 generation",
                       f"{len(wire)} bytes")

    # Default invocation (4 records, seed 17) still works as published.
    proc_default = subprocess.run(
        [sys.executable, P29_PATH], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    default_ref = json.loads(proc_default.stdout) if proc_default.returncode == 0 else {}
    ok &= report.check(proc_default.returncode == 0 and len(default_ref.get("events", [])) == 20,
                       "default `P29.py` (4 records) yields 20 events",
                       len(default_ref.get("events", [])))

    # The natural command matching the brief's 109 rows keeps the default seed.
    proc_109 = subprocess.run(
        [sys.executable, P29_PATH, str(RECORDS)],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    ref_109 = json.loads(proc_109.stdout) if proc_109.returncode == 0 else {}
    wire_109 = base64.b64decode(ref_109.get("wire_base64", "")) if ref_109 else b""
    ok &= report.check(
        proc_109.returncode == 0 and len(ref_109.get("events", [])) == EXPECTED_FIELDS
        and wire_109 == wire,
        "`P29.py 109` (default seed 17) is the same 109-row/545-field sample",
        f"events={len(ref_109.get('events', []))}, wire_bytes={len(wire_109)}",
    )

    # --- Parse all 545 fields and compare with the event oracle -----------
    t0 = time.perf_counter()
    fields = st.parse_all(wire)
    parse_ms = (time.perf_counter() - t0) * 1000.0
    report.metric("parse_all_elapsed_ms", round(parse_ms, 3))
    ok &= report.check(len(fields) == EXPECTED_FIELDS, "parser emits exactly 545 fields",
                       len(fields))
    ok &= report.check([f.seq for f in fields] == list(range(EXPECTED_FIELDS)),
                       "global seq is contiguous 0..544 (no resend/gap)")

    mismatch = 0
    for field, event in zip(fields, ref_events):
        _end, cell = event
        _tag, col, value = cell
        if field.col != col or field.value != value:
            mismatch += 1
    ok &= report.check(mismatch == 0,
                       "every field's column + decoded value match P29 events",
                       f"mismatches={mismatch}")

    # Raw text / raw bytes preservation against event span offsets.
    raw_mismatch = 0
    ends = [off for off, _ in ref_events]
    starts = [0] + ends[:-1]
    for field, start, end in zip(fields, starts, ends):
        expected_raw = wire[start:end - 1]  # strip the single delimiter byte
        if field.raw != expected_raw or field.raw_text != expected_raw.decode("utf-8"):
            raw_mismatch += 1
    ok &= report.check(raw_mismatch == 0, "every field preserves exact raw text/bytes",
                       f"raw_mismatches={raw_mismatch}")

    rows = sorted({f.row for f in fields})
    widths = {r: sorted(f.col for f in fields if f.row == r) for r in rows}
    ok &= report.check(len(rows) == RECORDS and all(w == [0, 1, 2, 3, 4] for w in widths.values()),
                       "109 rows, each with columns 0..4", f"rows={len(rows)}")

    kind_counts: dict[str, int] = {}
    for f in fields:
        kind_counts[f.kind] = kind_counts.get(f.kind, 0) + 1
    report.metric("kind_null_real_marker", kind_counts.get(st.KIND_NULL, 0))
    report.metric("kind_empty_string", kind_counts.get(st.KIND_EMPTY, 0))
    report.metric("kind_literal_null_text", kind_counts.get(st.KIND_LITERAL_NULL, 0))
    report.metric("kind_other_text", kind_counts.get(st.KIND_TEXT, 0))
    ok &= report.check(
        kind_counts == {"null": 91, "empty": 93, "literal_null": 91, "text": 270},
        "null/empty/literal/text counts match the seeded sample", kind_counts,
    )

    # Adjacent null-ish forms, including the exact row-2 triple.
    adjacent_pairs = 0
    for row in range(RECORDS):
        row_kinds = [f.kind for f in fields if f.row == row]
        for a, b in zip(row_kinds, row_kinds[1:]):
            if a != st.KIND_TEXT and b != st.KIND_TEXT:
                adjacent_pairs += 1
    report.metric("adjacent_nullish_pairs", adjacent_pairs)
    ok &= report.check(adjacent_pairs == 103,
                       "all adjacent null-ish pairs preserved", adjacent_pairs)

    row2 = [f for f in fields if f.row == 2]
    triple = row2[2:5]
    report.metric(
        "row2_cols_2_4",
        [
            {"col": f.col, "kind": f.kind, "value": f.value,
             "raw_text": f.raw_text}
            for f in triple
        ],
    )
    ok &= report.check(
        [f.kind for f in triple] == ["null", "literal_null", "empty"]
        and [f.value for f in triple] == [None, "\\N", ""],
        "row 2 cols 2-4 = real NULL, literal \\N text, empty string",
        [(f.kind, f.value, f.raw_text) for f in triple],
    )

    # --- Single-byte access: readability exactly at the delimiter step ----
    byte_fields, emitted_at = test_mod.run_bytewise(wire)
    expected_steps = ends  # P29 end offsets == feed step when delimiter lands
    timing_ok = emitted_at == expected_steps and len(byte_fields) == EXPECTED_FIELDS
    report.metric("bytewise_fields", len(byte_fields))
    report.metric("bytewise_timing_exact", timing_ok)
    ok &= report.check(timing_ok,
                       "byte-at-a-time: each field readable on the exact delimiter byte",
                       f"fields={len(emitted_at)}")

    # --- Handoff at EVERY byte cut: state carry + 96-byte budget ----------
    max_frame = 0
    max_pending = 0
    cut_mismatches = 0
    budget_violations = 0
    sensitive_cuts = 0
    t0 = time.perf_counter()
    for cut in range(len(wire) + 1):
        cut_fields, state, frame_size, lane_a, _lane_b = test_mod.parse_with_switch_at(
            wire, cut, bytewise_tail=False
        )
        max_frame = max(max_frame, frame_size)
        max_pending = max(max_pending, len(state.pending))
        if frame_size > STATE_BUDGET:
            budget_violations += 1
        if [test_mod.compact(f) for f in cut_fields] != test_mod.EXPECTED_TUPLES:
            cut_mismatches += 1
        if test_mod.cut_is_sensitive(wire, cut):
            sensitive_cuts += 1
        if lane_a.released is not True:
            cut_mismatches += 1
    sweep_ms = (time.perf_counter() - t0) * 1000.0
    report.metric("handoff_cuts_checked", len(wire) + 1)
    report.metric("sensitive_cuts_inside_escape_or_utf8", sensitive_cuts)
    report.metric("handoff_sweep_elapsed_ms", round(sweep_ms, 1))
    report.metric("lane_state_max_frame_bytes", max_frame)
    report.metric("lane_state_budget_bytes", STATE_BUDGET)
    report.metric("lane_state_max_pending_raw_bytes", max_pending)
    ok &= report.check(cut_mismatches == 0,
                       "every handoff cut reproduces all 545 fields in order "
                       "(old lane released, seq contiguous)",
                       f"mismatches={cut_mismatches}")
    ok &= report.check(budget_violations == 0 and max_frame <= STATE_BUDGET,
                       "each lane carries at most 96 bytes of state",
                       f"max_frame={max_frame}, violations={budget_violations}")
    ok &= report.check(max_pending <= 9,
                       "longest pending raw field in the sample is 9 bytes",
                       max_pending)

    # --- Bytewise switch chain at all sensitive cuts ---------------------
    cuts = {k for k in range(len(wire) + 1) if test_mod.cut_is_sensitive(wire, k)}
    cuts.update(ends[10:16])
    chain_fields, switches = test_mod.run_bytewise_switch_chain(wire, sorted(cuts))
    chain_ok = (
        len(chain_fields) == EXPECTED_FIELDS
        and [test_mod.compact(f) for f in chain_fields] == test_mod.EXPECTED_TUPLES
        and [f.seq for f in chain_fields] == list(range(EXPECTED_FIELDS))
    )
    report.metric("bytewise_sensitive_chain_switches", switches)
    report.metric("bytewise_sensitive_chain_match", chain_ok)
    ok &= report.check(chain_ok,
                       "single-byte chain switching read end inside escapes/Chinese "
                       "keeps every column aligned and sends no field twice",
                       f"switches={switches}, fields={len(chain_fields)}")

    # --- Exactly-once / release semantics explicit probe ------------------
    lane = st.Lane("verify-once")
    got = lane.feed(wire[: len(wire) // 2])
    state = lane.switch()
    released_old = lane.released
    successor = st.Lane.resume("verify-once-next", state)
    rest = successor.feed(wire[len(wire) // 2 :])
    once_ok = (
        released_old
        and [f.seq for f in got + rest] == list(range(EXPECTED_FIELDS))
        and state.seq == len(got)
    )
    try:
        lane.feed(b"x")
        old_feed_blocked = False
    except st.LaneReleasedError:
        old_feed_blocked = True
    ok &= report.check(once_ok and old_feed_blocked,
                       "handoff releases old block; successor continues seq; "
                       "released lane rejects further reads",
                       f"old_released={released_old}, old_feed_blocked={old_feed_blocked}")

    return ok and not report.failures


def main() -> int:
    # Keep Chinese observation text readable even under a C locale / pipe.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass

    started = time.perf_counter()
    report = Report()
    report.line("=" * 78)
    report.line("P29 streaming escaped-TSV verification")
    report.line(f"invocation: {sys.executable} verify.py")
    report.line(f"time: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    report.line("=" * 78)

    tests_ok, test_mod = run_test_suite(report)
    observations_ok = collect_observations(report, test_mod)

    elapsed = time.perf_counter() - started
    report.line()
    report.line("=" * 78)
    report.line("VERIFICATION SUMMARY")
    report.line("=" * 78)
    report.line(f"  unit/integration tests : {'PASS' if tests_ok else 'FAIL'}")
    report.line(f"  oracle & metric checks : {'PASS' if observations_ok else 'FAIL'}")
    report.line(f"  total elapsed          : {elapsed:.2f}s")
    if report.failures:
        report.line("  failures:")
        for item in report.failures:
            report.line(f"    - {item}")
    overall = tests_ok and observations_ok and not report.failures
    report.line(f"  RESULT: {'VERIFY OK' if overall else 'VERIFY FAILED'}")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
