"""Tests for the P29 streaming escaped-TSV implementation.

Run either::

    /usr/local/bin/python3 -m unittest discover -s tests -v

or via the project entry::

    /usr/local/bin/python3 verify.py

The oracle is the published ``P29.py`` reference material: the in-process
corpus is generated with ``P29.tab_fields(random.Random(17), 109)`` and a
separate test runs ``P29.py 109 17`` as a real subprocess.
"""

from __future__ import annotations

import base64
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import P29  # noqa: E402  (preserved public reference material)
import stream_tsv as st  # noqa: E402

RECORDS = 109
SEED = 17
FIELD_COUNT = RECORDS * 5  # 545
STATE_BUDGET = 96


# ---------------------------------------------------------------------------
# Oracle construction from P29's own event trace
# ---------------------------------------------------------------------------

def build_oracle(records: int = RECORDS, seed: int = SEED):
    pack = P29.tab_fields(random.Random(seed), records)
    wire = bytes(pack.data)
    events = pack.events  # [[end_offset, ['cell', col, expected_value]], ...]
    ends = [off for off, _ in events]
    starts = [0] + ends[:-1]
    expected = []
    for i, ((end, event), start) in enumerate(zip(events, starts)):
        tag, col, value = event
        assert tag == "cell"
        span = wire[start:end]
        assert span[-1] in (st.TAB, st.LF)
        expected.append(
            {
                "seq": i,
                "row": i // 5,
                "col": col,
                "raw": span[:-1],
                "delim": span[-1],
                "value": value,
            }
        )
    return wire, expected


WIRE, EXPECTED = build_oracle()
EXPECTED_TUPLES = [
    (e["seq"], e["row"], e["col"], e["raw"], e["value"]) for e in EXPECTED
]


def compact(field: st.Field):
    return (field.seq, field.row, field.col, field.raw, field.value)


def run_chunked(wire: bytes, sizes) -> list[st.Field]:
    parser = st.StreamingTSV()
    fields: list[st.Field] = []
    pos = 0
    for size in sizes:
        if size <= 0:
            continue
        chunk = wire[pos : pos + size]
        pos += len(chunk)
        parser.feed(chunk)
        fields.extend(parser.drain())
    assert pos == len(wire)
    fields.extend(parser.drain())
    return fields


def run_bytewise(wire: bytes) -> tuple[list[st.Field], list[int]]:
    """Feed one byte per step; return fields and the feed-step at which each
    field became readable (step == number of bytes fed so far)."""
    parser = st.StreamingTSV()
    fields: list[st.Field] = []
    emitted_at: list[int] = []
    for step in range(1, len(wire) + 1):
        parser.feed(wire[step - 1 : step])
        for field in parser.drain():
            fields.append(field)
            emitted_at.append(step)
    return fields, emitted_at


def parse_with_switch_at(wire: bytes, cut: int, bytewise_tail: bool = False):
    """Feed ``wire[:cut]`` on lane A, hand off state to lane B, finish there."""
    lane_a = st.Lane("A")
    got_a = lane_a.feed(wire[:cut])
    state = lane_a.switch()  # snapshots + releases A's old block
    frame = state.to_bytes()
    restored = st.HandoffState.from_bytes(frame)
    assert restored == state
    lane_b = st.Lane.resume("B", restored)
    got_b: list[st.Field] = []
    tail = wire[cut:]
    if bytewise_tail:
        for byte in tail:
            got_b.extend(lane_b.feed(bytes([byte])))
    else:
        got_b = lane_b.feed(tail)
    return got_a + got_b, state, len(frame), lane_a, lane_b


def cut_is_sensitive(wire: bytes, cut: int) -> bool:
    """True when the cut lands inside a backslash escape or a UTF-8 char."""
    if 0 < cut <= len(wire) and wire[cut - 1] == 0x5C:
        return True  # cut immediately after a backslash
    if cut < len(wire) and 0x80 <= wire[cut] <= 0xBF:
        return True  # successor begins with a UTF-8 continuation byte
    return False


def run_bytewise_switch_chain(wire: bytes, cuts) -> tuple[list[st.Field], int]:
    """Feed one byte at a time; hand off to a fresh lane at each cut.

    Each handoff carries the compact state frame; the old lane is released.
    Returns the collected fields and the number of handoffs performed.
    """
    switch_at = {c for c in cuts if 0 < c < len(wire)}
    lane = st.Lane("chain-0")
    fields: list[st.Field] = []
    active_id = 0
    for idx, byte in enumerate(wire):
        step = idx + 1
        fields.extend(lane.feed(bytes([byte])))
        if step in switch_at:
            state = lane.switch()
            assert len(state.to_bytes()) <= STATE_BUDGET
            active_id += 1
            lane = st.Lane.resume(f"chain-{active_id}", state)
    fields.extend(lane.drain())
    return fields, active_id


# ---------------------------------------------------------------------------
# Unit-level decoder / classification
# ---------------------------------------------------------------------------

class TestDecoderClassification(unittest.TestCase):
    def test_six_reference_tokens(self):
        cases = [
            (st.RAW_NULL_MARKER, None, st.KIND_NULL, st.NULL_TYPE_MARKER),
            (b"", "", st.KIND_EMPTY, st.NULL_TYPE_EMPTY),
            (st.RAW_LITERAL_NULL, "\\N", st.KIND_LITERAL_NULL, st.NULL_TYPE_LITERAL),
            (b"cat\\tblue", "cat\tblue", st.KIND_TEXT, st.NULL_TYPE_NONE),
            ("样本".encode("utf-8"), "样本", st.KIND_TEXT, st.NULL_TYPE_NONE),
            (b"a\\nb", "a\nb", st.KIND_TEXT, st.NULL_TYPE_NONE),
        ]
        for raw, value, kind, null_type in cases:
            with self.subTest(raw=raw):
                decoded, got_kind, got_null_type = st.decode_raw_field(raw)
                self.assertEqual(decoded, value)
                self.assertEqual(got_kind, kind)
                self.assertEqual(got_null_type, null_type)

    def test_three_null_shapes_are_distinct(self):
        wire = (
            st.RAW_NULL_MARKER + b"\t"
            + st.RAW_LITERAL_NULL + b"\t"
            + b"" + b"\n"
        )
        fields = st.parse_all(wire)
        self.assertEqual(len(fields), 3)
        self.assertEqual(
            [(f.col, f.kind, f.null_type, f.value, f.raw) for f in fields],
            [
                (0, st.KIND_NULL, st.NULL_TYPE_MARKER, None, st.RAW_NULL_MARKER),
                (1, st.KIND_LITERAL_NULL, st.NULL_TYPE_LITERAL, "\\N", st.RAW_LITERAL_NULL),
                (2, st.KIND_EMPTY, st.NULL_TYPE_EMPTY, "", b""),
            ],
        )
        self.assertTrue(fields[0].is_null)
        self.assertTrue(fields[2].is_empty_string)
        self.assertTrue(fields[1].is_literal_null_marker)
        # Raw text is the original transmitted text, escapes untouched.
        self.assertEqual(fields[0].raw_text, r"\N")
        self.assertEqual(fields[1].raw_text, r"\\N")
        self.assertEqual(fields[2].raw_text, "")
        # Records are JSON-serializable and raw_b64 round-trips.
        for f in fields:
            d = f.to_dict()
            json.dumps(d, ensure_ascii=False)
            self.assertEqual(base64.b64decode(d["raw_b64"]), f.raw)

    def test_escaped_controls_and_unknown_escape(self):
        self.assertEqual(st.parse_all(b"a\\tb\\nc\\\\d\n")[0].value, "a\tb\nc\\d")
        # A lone trailing backslash inside a complete field is preserved leniently.
        f = st.parse_all(b"abc\\\t")[0]
        self.assertEqual(f.raw, b"abc\\")


# ---------------------------------------------------------------------------
# Full P29 oracle: 109 rows / 545 fields
# ---------------------------------------------------------------------------

class TestP29Oracle109(unittest.TestCase):
    def test_corpus_dimensions(self):
        self.assertEqual(len(WIRE), 2786)
        self.assertEqual(len(EXPECTED), FIELD_COUNT)
        self.assertEqual(len({e["row"] for e in EXPECTED}), RECORDS)
        # Exactly four TABs and one LF per row, in the reference layout.
        self.assertEqual(WIRE.count(st.TAB), RECORDS * 4)
        self.assertEqual(WIRE.count(st.LF), RECORDS)

    def test_parse_all_matches_every_event(self):
        fields = st.parse_all(WIRE)
        self.assertEqual(len(fields), FIELD_COUNT)
        for f, e in zip(fields, EXPECTED):
            with self.subTest(seq=f.seq):
                self.assertEqual(compact(f), EXPECTED_TUPLES[f.seq])
                self.assertEqual(f.row, e["row"])
                self.assertEqual(f.col, e["col"])
                self.assertEqual(f.raw, e["raw"])
                self.assertEqual(f.value, e["value"])
                self.assertEqual(f.raw_text, e["raw"].decode("utf-8"))
                if e["value"] is None:
                    self.assertEqual(f.kind, st.KIND_NULL)
                    self.assertEqual(f.null_type, st.NULL_TYPE_MARKER)
                elif e["raw"] == b"":
                    self.assertEqual(f.kind, st.KIND_EMPTY)
                    self.assertEqual(f.null_type, st.NULL_TYPE_EMPTY)
                elif e["raw"] == st.RAW_LITERAL_NULL:
                    self.assertEqual(f.kind, st.KIND_LITERAL_NULL)
                    self.assertEqual(f.null_type, st.NULL_TYPE_LITERAL)
                else:
                    self.assertEqual(f.kind, st.KIND_TEXT)
                    self.assertIsNone(f.null_type)

    def test_kind_counts_match_reference_mix(self):
        fields = st.parse_all(WIRE)
        counts = {k: 0 for k in (st.KIND_NULL, st.KIND_EMPTY, st.KIND_LITERAL_NULL, st.KIND_TEXT)}
        for f in fields:
            counts[f.kind] += 1
        self.assertEqual(
            counts,
            {"null": 91, "empty": 93, "literal_null": 91, "text": 270},
        )

    def test_adjacent_null_shapes_preserved_in_row_two(self):
        # Seed 17, row index 2 has cols 2..4 = real marker, literal marker,
        # empty string adjacent -- the exact boundary case from the brief.
        row2 = [f for f in st.parse_all(WIRE) if f.row == 2]
        self.assertEqual([f.col for f in row2], [0, 1, 2, 3, 4])
        triple = row2[2:5]
        self.assertEqual([f.kind for f in triple],
                         [st.KIND_NULL, st.KIND_LITERAL_NULL, st.KIND_EMPTY])
        self.assertEqual([f.value for f in triple], [None, "\\N", ""])
        self.assertEqual([f.raw for f in triple],
                         [st.RAW_NULL_MARKER, st.RAW_LITERAL_NULL, b""])

    def test_adjacent_nullish_pairs_are_all_preserved(self):
        fields = st.parse_all(WIRE)
        forms = [f.kind for f in fields]
        pairs = 0
        for row in range(RECORDS):
            rf = forms[row * 5 : (row + 1) * 5]
            for a, b in zip(rf, rf[1:]):
                if a != st.KIND_TEXT and b != st.KIND_TEXT:
                    pairs += 1
        self.assertEqual(pairs, 103)


class TestP29Subprocess(unittest.TestCase):
    """Actually execute the published reference as ``P29.py 109 17``."""

    def test_subprocess_json_oracle(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "P29.py"), str(RECORDS), str(SEED)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        ref = json.loads(proc.stdout)
        wire = base64.b64decode(ref["wire_base64"])
        self.assertEqual(wire, WIRE)
        self.assertEqual(len(ref["events"]), FIELD_COUNT)
        fields = st.parse_all(wire)
        for f, event in zip(fields, ref["events"]):
            _end, cell = event
            _tag, col, value = cell
            self.assertEqual((f.col, f.value), (col, value))

    def test_default_arguments_still_work(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "P29.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        ref = json.loads(proc.stdout)
        self.assertEqual(len(ref["events"]), 20)  # 4 records * 5 fields


# ---------------------------------------------------------------------------
# Single-byte access and delimiter arrival timing
# ---------------------------------------------------------------------------

class TestByteAtATime(unittest.TestCase):
    def test_field_readable_exactly_when_delimiter_arrives(self):
        fields, emitted_at = run_bytewise(WIRE)
        self.assertEqual(len(fields), FIELD_COUNT)
        # P29 event offsets are the cumulative byte position AFTER the
        # delimiter; the field must become readable on exactly that feed step.
        expected_steps = [off for off, _ in P29.tab_fields(
            random.Random(SEED), RECORDS).events]
        self.assertEqual(emitted_at, expected_steps)
        self.assertEqual([compact(f) for f in fields], EXPECTED_TUPLES)

    def test_pull_api_returns_none_before_delimiter(self):
        parser = st.StreamingTSV()
        # First field of the seed-17 wire is the 6-byte 样本 + TAB (offset 7).
        for step in range(1, 7):
            parser.feed(WIRE[step - 1 : step])
            self.assertIsNone(parser.read_field(), msg=f"step {step}")
        parser.feed(WIRE[6:7])  # the TAB
        first = parser.read_field()
        self.assertIsNotNone(first)
        self.assertEqual((first.row, first.col, first.raw), (0, 0, "样本".encode()))
        self.assertIsNone(parser.read_field())

    def test_late_columns_do_not_block_earlier_fields(self):
        # Feed one complete column (raw + its delimiter) at a time with gaps.
        parser = st.StreamingTSV()
        pack = P29.tab_fields(random.Random(SEED), RECORDS)
        offsets = [off for off, _ in pack.events]
        previous = 0
        seen = []
        for i, end in enumerate(offsets):
            chunk = WIRE[previous:end]
            previous = end
            got = parser.feed_fields(chunk)
            self.assertEqual(len(got), 1)  # exactly this column becomes ready
            seen.append(got[0])
        self.assertEqual(len(seen), FIELD_COUNT)
        self.assertEqual([f.seq for f in seen], list(range(FIELD_COUNT)))


# ---------------------------------------------------------------------------
# Chunking strategies
# ---------------------------------------------------------------------------

class TestChunking(unittest.TestCase):
    def test_fixed_small_chunk_sizes(self):
        for size in range(1, 17):
            with self.subTest(chunk_size=size):
                fields = run_chunked(WIRE, [size] * ((len(WIRE) + size - 1) // size))
                self.assertEqual([compact(f) for f in fields], EXPECTED_TUPLES)

    def test_deterministic_random_chunkings(self):
        rng = random.Random(20261212)
        for trial in range(120):
            sizes = []
            remaining = len(WIRE)
            while remaining > 0:
                size = rng.randint(1, 23)
                sizes.append(min(size, remaining))
                remaining -= size
            fields = run_chunked(WIRE, sizes)
            self.assertEqual([compact(f) for f in fields], EXPECTED_TUPLES,
                             msg=f"trial {trial} sizes {sizes[:10]}...")

    def test_chunks_cut_inside_sensitive_sequences(self):
        # Every single boundary of the tiny adversarial wire is exercised.
        wire = (
            st.RAW_NULL_MARKER + b"\t"
            + st.RAW_LITERAL_NULL + b"\t"
            + "样本".encode() + b"\t"
            + b"a\\nb" + b"\n"
        )
        expected = st.parse_all(wire)
        self.assertEqual(len(expected), 4)
        for cut in range(len(wire) + 1):
            with self.subTest(cut=cut):
                fields, _state, _frame, _a, _b = parse_with_switch_at(wire, cut)
                self.assertEqual([compact(f) for f in fields],
                                 [compact(f) for f in expected])
                byte_fields = run_chunked(wire, [1] * len(wire))
                self.assertEqual([compact(f) for f in byte_fields],
                                 [compact(f) for f in expected])


# ---------------------------------------------------------------------------
# Reader handoff: state carry, 96-byte budget, release, exactly-once
# ---------------------------------------------------------------------------

class TestHandoff(unittest.TestCase):
    def test_frame_roundtrip_and_budget_at_every_cut(self):
        max_frame = 0
        max_pending = 0
        sensitive_cuts = []
        for cut in range(len(WIRE) + 1):
            fields, state, frame_size, lane_a, lane_b = parse_with_switch_at(
                WIRE, cut, bytewise_tail=False
            )
            max_frame = max(max_frame, frame_size)
            max_pending = max(max_pending, len(state.pending))
            self.assertLessEqual(
                frame_size, STATE_BUDGET,
                msg=f"state frame {frame_size} > 96 at cut {cut}",
            )
            self.assertEqual([compact(f) for f in fields], EXPECTED_TUPLES,
                             msg=f"mismatch at handoff cut {cut}")
            self.assertEqual([f.seq for f in fields], list(range(FIELD_COUNT)))
            self.assertTrue(lane_a.released)
            # The released old block must never emit again.
            with self.assertRaises(st.LaneReleasedError):
                lane_a.feed(b"\t")
            with self.assertRaises(st.LaneReleasedError):
                lane_a.read_field()
            self.assertFalse(lane_b.released)
            if cut_is_sensitive(WIRE, cut):
                sensitive_cuts.append(cut)
        self.assertGreater(len(sensitive_cuts), 100)
        # Observed metrics are recorded on the class for verify.py reporting.
        TestHandoff.max_frame_bytes = max_frame
        TestHandoff.max_pending_bytes = max_pending
        TestHandoff.sensitive_cut_count = len(sensitive_cuts)
        self.assertLessEqual(max_pending, 9)
        self.assertLessEqual(max_frame, STATE_BUDGET)

    def test_bytewise_switch_chain_at_every_sensitive_cut(self):
        """Single-byte接入; switch read end exactly inside escapes/Chinese."""
        cuts = {k for k in range(len(WIRE) + 1) if cut_is_sensitive(WIRE, k)}
        # Also force switches at the row-2 adjacency region boundaries.
        pack = P29.tab_fields(random.Random(SEED), RECORDS)
        ends = [off for off, _ in pack.events]
        cuts.update(ends[10:16])  # around row 2 (fields 10..14)
        fields, switches = run_bytewise_switch_chain(WIRE, sorted(cuts))
        self.assertGreater(switches, 100)
        self.assertEqual(len(fields), FIELD_COUNT)
        self.assertEqual([compact(f) for f in fields], EXPECTED_TUPLES)
        self.assertEqual([f.seq for f in fields], list(range(FIELD_COUNT)))

    def test_repeated_handoffs_with_random_cuts(self):
        rng = random.Random(777)
        for trial in range(40):
            cuts = sorted({rng.randint(0, len(WIRE)) for _ in range(rng.randint(1, 12))})
            cuts = [c for c in cuts if 0 < c < len(WIRE)]
            lane = st.Lane("rand")
            fields: list[st.Field] = []
            prev = 0
            for cut in cuts + [len(WIRE)]:
                fields.extend(lane.feed(WIRE[prev:cut]))
                prev = cut
                if cut < len(WIRE):
                    state = lane.switch()
                    lane = st.Lane.resume("rand-next", state)
            fields.extend(lane.drain())
            self.assertEqual([compact(f) for f in fields], EXPECTED_TUPLES, msg=trial)

    def test_resume_continues_sequence_and_never_resends(self):
        parser = st.StreamingTSV()
        first = parser.feed_fields(WIRE[:1400])
        state = parser.state()
        self.assertEqual(state.seq, len(first))
        resumed = st.StreamingTSV.resume(state)
        second = resumed.feed_fields(WIRE[1400:])
        all_fields = first + second
        self.assertEqual([f.seq for f in all_fields], list(range(FIELD_COUNT)))
        # A snapshot's seq is the first future sequence number.
        self.assertEqual(resumed.fields_emitted, FIELD_COUNT)
        # Snapshot frame is binary-safe and versioned.
        raw_frame = state.to_bytes()
        self.assertTrue(raw_frame.startswith(st.FRAME_MAGIC))
        self.assertEqual(st.HandoffState.from_bytes(raw_frame), state)

    def test_corrupt_frame_rejected(self):
        good = st.HandoffState(b"abc", 1, 2, 3, 4).to_bytes()
        with self.assertRaises(st.HandoffStateError):
            st.HandoffState.from_bytes(b"nope" + good[6:])
        with self.assertRaises(st.HandoffStateError):
            st.HandoffState.from_bytes(good[:-1])
        with self.assertRaises(st.HandoffStateError):
            st.HandoffState.from_bytes(good + b"x")


# ---------------------------------------------------------------------------
# CLI end-to-end
# ---------------------------------------------------------------------------

class TestSolutionCLI(unittest.TestCase):
    def test_jsonl_stdout_matches_oracle(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "solution.py"), "--jsonl"],
            cwd=ROOT,
            input=WIRE,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode())
        records = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines()]
        self.assertEqual(len(records), FIELD_COUNT)
        for rec, e in zip(records, EXPECTED):
            self.assertEqual(rec["row"], e["row"])
            self.assertEqual(rec["col"], e["col"])
            self.assertEqual(rec["value"], e["value"])
            self.assertEqual(base64.b64decode(rec["raw_b64"]), e["raw"])

    def test_file_argument_and_summary(self):
        with tempfile.NamedTemporaryFile(suffix=".wire", delete=False) as handle:
            handle.write(WIRE)
            path = handle.name
        try:
            proc = subprocess.run(
                [sys.executable, os.path.join(ROOT, "solution.py"), path, "--summary"],
                cwd=ROOT,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode())
            summary = proc.stderr.decode()
            self.assertIn("fields=545", summary)
            self.assertIn("rows=109", summary)
            self.assertIn("null_markers=91", summary)
            self.assertIn("empty_strings=93", summary)
            self.assertIn("literal_null_text=91", summary)
            payload = json.loads(proc.stdout.decode())
            self.assertEqual(len(payload), FIELD_COUNT)
        finally:
            os.unlink(path)


class TestOtherSeedsAndSizes(unittest.TestCase):
    """The format contract is seed-independent; exercise other random samples."""

    def test_multiple_seeds_full_oracle_and_handoffs(self):
        rng = random.Random(31337)
        for seed in (1, 42, 78776):
            with self.subTest(seed=seed):
                wire, expected = build_oracle(RECORDS, seed)
                tuples = [(e["seq"], e["row"], e["col"], e["raw"], e["value"])
                          for e in expected]
                fields = st.parse_all(wire)
                self.assertEqual([compact(f) for f in fields], tuples)

                # Byte-at-a-time timing against this seed's own offsets.
                byte_fields, emitted_at = run_bytewise(wire)
                pack = P29.tab_fields(random.Random(seed), RECORDS)
                self.assertEqual(emitted_at, [off for off, _ in pack.events])
                self.assertEqual([compact(f) for f in byte_fields], tuples)

                # Random handoff cuts, each carrying <= 96 bytes of state.
                cuts = {rng.randint(0, len(wire)) for _ in range(24)}
                for cut in cuts:
                    cut_fields, state, frame_size, _a, _b = parse_with_switch_at(wire, cut)
                    self.assertLessEqual(frame_size, STATE_BUDGET)
                    self.assertEqual([compact(f) for f in cut_fields], tuples)

                # Bytewise chain across every sensitive cut of this seed.
                sensitive = {k for k in range(len(wire) + 1) if cut_is_sensitive(wire, k)}
                chain_fields, switches = run_bytewise_switch_chain(wire, sorted(sensitive))
                self.assertEqual([compact(f) for f in chain_fields], tuples)
                self.assertGreater(switches, 50)

    def test_small_and_single_row_samples(self):
        for records in (1, 2, 7):
            wire, expected = build_oracle(records, seed=1234)
            tuples = [(e["seq"], e["row"], e["col"], e["raw"], e["value"])
                      for e in expected]
            self.assertEqual(len(expected), records * 5)
            self.assertEqual([compact(f) for f in st.parse_all(wire)], tuples)
            for cut in (0, 1, len(wire) // 2, len(wire)):
                cut_fields, state, frame_size, _a, _b = parse_with_switch_at(wire, cut)
                self.assertEqual([compact(f) for f in cut_fields], tuples)
                self.assertLessEqual(frame_size, STATE_BUDGET)


if __name__ == "__main__":
    unittest.main(verbosity=2)
