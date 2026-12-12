#!/usr/local/bin/python3
"""Local acceptance verifier for the P07 streaming parser task.

Run from the project root (or any directory) with::

    /usr/local/bin/python3 verify.py

The script uses the shipped ``P07.py`` generator as the oracle and exercises
``p07_decoder.py`` against the requirements in the task prompt:

* values completed inside a chunk are returned by that same ``feed`` call;
* the first integer in a packed field is visible before the rest of its body
  and the following large metadata field are complete;
* length-delimited metadata containing tag/continuation look-alikes is opaque;
* loose and packed values from a seed-17, 327-record replay match the reference
  events exactly, in order and exactly once;
* a checkpoint handed to a replacement reader is at most 64 bytes and the new
  reader resumes at the first unconfirmed byte without rereading input;
* arbitrary chunk boundaries, every split of a small replay, synthetic
  max-width varints, truncation and malformed checkpoints are handled;
* the real ``P07.py`` CLI output decodes identically;
* observed size/latency/memory metrics are printed as JSON.

The process exits non-zero if any check or test group fails.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import subprocess
import sys
import time
import traceback
import tracemalloc
from pathlib import Path
from typing import Any, Callable

# Keep the verification workspace free of bytecode caches from this entry run.
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import P07  # noqa: E402  (shipped public reference material)
import p07_decoder as pd  # noqa: E402  (project implementation)

P07_SHA256 = (
    "7a16a8049763420e2d4f63fc576c40380c3b3e5815ec846d2c659ec1bf00c4e4"
)
CANONICAL_SEED = 17
CANONICAL_RECORDS = 327
EXPECTED_CANONICAL_BYTES = 42978
EXPECTED_CANONICAL_EVENTS = 981


# ---------------------------------------------------------------------------
# Test fixtures and small helpers
# ---------------------------------------------------------------------------
def reference_stream(seed: int, records: int) -> tuple[bytes, list[list]]:
    """Run the shipped P07 generator and return wire bytes and expected events."""

    pack = P07.packed_fields(random.Random(seed), records)
    return bytes(pack.data), [list(event) for event in pack.events]


def vint(value: int) -> bytes:
    return pd.encode_varint(value)


def build_lookalike_fixture() -> tuple[bytes, list[list]]:
    """Hand-built stream with fake tags inside an opaque metadata body."""

    wire = bytearray()
    expected: list[list] = []

    wire.extend(b"\x08")
    wire.extend(vint(7))
    expected.append([len(wire), ["value", 7]])

    packed_values = [1, 127, 128, 300]
    packed_body = b"".join(vint(value) for value in packed_values)
    wire.extend(b"\x0a")
    wire.extend(vint(len(packed_body)))
    for value in packed_values:
        wire.extend(vint(value))
        expected.append([len(wire), ["value", value]])

    # This whole byte string is the payload of field 2.  It deliberately
    # contains a complete fake loose value, a fake length-delimited field and
    # unterminated-looking continuation runs.
    metadata = (
        b"\x08" + vint(68418)
        + b"\x12" + vint(3) + b"\xff\x80\x01"
        + b"\x0a" + b"\x08" + vint(99)
        + b"\x80\x80\x80"
    )
    wire.extend(b"\x12")
    wire.extend(vint(len(metadata)))
    wire.extend(metadata)
    return bytes(wire), expected


def build_hostile_replay(records: int = 327) -> tuple[bytes, list[list]]:
    """Independent 327-record grammar fixture with wide/mixed varints."""

    wire = bytearray()
    expected: list[list] = []

    for index in range(records):
        if index % 3 == 0:
            loose_value = index
        else:
            loose_value = (128 ** (index % 3)) + index

        packed_a = (1 << (7 * (index % 5))) + index
        packed_b = (1 << (7 * (1 + index % 4))) - 1

        wire.extend(b"\x08")
        wire.extend(vint(loose_value))
        expected.append([len(wire), ["value", loose_value]])

        packed_body = vint(packed_a) + vint(packed_b)
        wire.extend(b"\x0a")
        wire.extend(vint(len(packed_body)))

        wire.extend(vint(packed_a))
        expected.append([len(wire), ["value", packed_a]])
        wire.extend(vint(packed_b))
        expected.append([len(wire), ["value", packed_b]])

        metadata = bytes((0x08, 0x0A, 0x12, 0xFF)) * (1 + index % 9)
        wire.extend(b"\x12")
        wire.extend(vint(len(metadata)))
        wire.extend(metadata)

    return bytes(wire), expected


WIRE_327, WANT_327 = reference_stream(CANONICAL_SEED, CANONICAL_RECORDS)
WIRE_04, WANT_04 = reference_stream(CANONICAL_SEED, 4)
LOOKALIKE_WIRE, LOOKALIKE_WANT = build_lookalike_fixture()
HOSTILE_WIRE, HOSTILE_WANT = build_hostile_replay(CANONICAL_RECORDS)


class TrackingReader:
    """Minimal file-like reader that records every source start position."""

    def __init__(self, data: bytes, start: int = 0) -> None:
        self.data = data
        self.pos = start
        self.start = start
        self.read_calls = 0
        self.read_starts: list[int] = []

    def read(self, size: int) -> bytes:
        self.read_calls += 1
        start = self.pos
        self.read_starts.append(start)
        chunk = self.data[start:start + size]
        self.pos += len(chunk)
        return chunk


def migrate_at(
    wire: bytes,
    split: int,
    *,
    suffix_chunk_size: int | None = None,
) -> tuple[list[list], bytes, pd.StreamDecoder]:
    """Decode ``wire[:split]``, checkpoint, restore and decode the suffix."""

    first = pd.StreamDecoder()
    head_events = first.feed(wire[:split])
    checkpoint = first.snapshot()

    second = pd.StreamDecoder.restore(checkpoint)
    if suffix_chunk_size is None:
        tail_events = second.feed(wire[split:])
    else:
        tail_events: list[list] = []
        for start in range(split, len(wire), suffix_chunk_size):
            tail_events.extend(
                second.feed(wire[start:start + suffix_chunk_size])
            )
    tail_events.extend(second.finish())

    return head_events + tail_events, checkpoint, second


class Reporter:
    def __init__(self) -> None:
        self.checks = 0
        self.passed = 0
        self.failures: list[str] = []
        self.observations: dict[str, Any] = {}

    def check(self, label: str, condition: bool, detail: str = "") -> bool:
        self.checks += 1
        if condition:
            self.passed += 1
            print("PASS  %-58s %s" % (label, detail))
        else:
            self.failures.append(label)
            print("FAIL  %-58s %s" % (label, detail))
        return condition

    def observe(self, key: str, value: Any) -> None:
        self.observations[key] = value

    def section(self, title: str) -> None:
        print("\n" + "=" * 78)
        print(title)
        print("=" * 78)


def run_group(reporter: Reporter, title: str, fn: Callable[[Reporter], None]) -> None:
    reporter.section(title)
    try:
        fn(reporter)
    except Exception as exc:  # A crashed group is a failed verification.
        reporter.check(
            "%s completed without an unexpected exception" % title,
            False,
            "%s: %s" % (type(exc).__name__, exc),
        )
        traceback.print_exc()


# ---------------------------------------------------------------------------
# Test groups
# ---------------------------------------------------------------------------
def test_reference_parity(r: Reporter) -> None:
    r.check(
        "P07.py sha256 matches published snapshot manifest",
        hashlib.sha256((HERE / "P07.py").read_bytes()).hexdigest() == P07_SHA256,
        P07_SHA256[:16],
    )

    cases = [
        (seed, records)
        for seed in (0, 17, 42, 20261212)
        for records in (0, 1, 2, 4, 7, 40, 327)
    ]
    whole_bad: list[tuple] = []
    byte_bad: list[tuple] = []

    for seed, records in cases:
        wire, expected = reference_stream(seed, records)
        if pd.decode(wire) != expected:
            whole_bad.append((seed, records, len(wire), len(expected)))

        byte_events = pd.decode_chunks(wire[index:index + 1] for index in range(len(wire)))
        if byte_events != expected:
            byte_bad.append((seed, records, len(wire), len(expected)))

    r.check("whole-buffer parity across 28 seed/record cases", not whole_bad, repr(whole_bad[:3]))
    r.check("byte-at-a-time parity across 28 seed/record cases", not byte_bad, repr(byte_bad[:3]))

    shape_ok = (
        len(WIRE_327) == EXPECTED_CANONICAL_BYTES
        and len(WANT_327) == EXPECTED_CANONICAL_EVENTS
    )
    r.check(
        "canonical seed=17 records=327 has expected replay shape",
        shape_ok,
        "wire=%d bytes events=%d" % (len(WIRE_327), len(WANT_327)),
    )
    r.observe("canonical_seed", CANONICAL_SEED)
    r.observe("canonical_records", CANONICAL_RECORDS)
    r.observe("canonical_wire_bytes", len(WIRE_327))
    r.observe("canonical_value_events", len(WANT_327))
    r.observe("canonical_first_event", WANT_327[0])
    r.observe("canonical_second_event", WANT_327[1])

    chunk_bad: list[int] = []
    for size in (1, 2, 3, 5, 7, 13, 32, 97, 257, 1000, 4096):
        chunks = [WIRE_327[pos:pos + size] for pos in range(0, len(WIRE_327), size)]
        if pd.decode_chunks(chunks) != WANT_327:
            chunk_bad.append(size)
    r.check("fixed chunk sizes preserve exact event sequence", not chunk_bad, repr(chunk_bad))

    rng = random.Random(78765)
    random_bad: list[int] = []
    random_trials = 50
    total_random_chunks = 0
    for trial in range(random_trials):
        chunks: list[bytes] = []
        pos = 0
        while pos < len(WIRE_327):
            step = rng.randrange(1, 81)
            chunks.append(WIRE_327[pos:pos + step])
            pos += step
        total_random_chunks += len(chunks)
        if pd.decode_chunks(chunks) != WANT_327:
            random_bad.append(trial)
    r.check(
        "50 random chunkings preserve exact event sequence",
        not random_bad,
        "trials=%d chunks=%d bad=%r" % (random_trials, total_random_chunks, random_bad[:3]),
    )
    r.observe("random_chunk_trials", random_trials)
    r.observe("random_chunk_count", total_random_chunks)


def test_incremental_visibility(r: Reporter) -> None:
    # One byte per feed: every returned event must be announced at the byte
    # whose end offset equals the number of bytes fed to that decoder.
    decoder = pd.StreamDecoder()
    emitted: list[list] = []
    timing_bad: list[tuple] = []
    fed = 0
    for byte in WIRE_327:
        produced = decoder.feed(bytes([byte]))
        fed += 1
        emitted.extend(produced)
        for event in produced:
            if event[0] != fed:
                timing_bad.append((fed, event))
    emitted.extend(decoder.finish())

    r.check("byte-by-byte replay equals reference", emitted == WANT_327, "events=%d" % len(emitted))
    r.check("each event is visible on its completing byte", not timing_bad, repr(timing_bad[:3]))

    # Chunked return contract: after each 97-byte block, every reference event
    # whose final byte lies in that block must already have been returned.
    decoder = pd.StreamDecoder()
    emitted = []
    early_bad: list[tuple] = []
    order_bad = False
    ready = 0
    block_size = 97
    for start in range(0, len(WIRE_327), block_size):
        end = min(start + block_size, len(WIRE_327))
        produced = decoder.feed(WIRE_327[start:end])
        for event in produced:
            if not (start < event[0] <= end):
                early_bad.append((start, end, event[0]))
        emitted.extend(produced)

        while ready < len(WANT_327) and WANT_327[ready][0] <= end:
            if ready >= len(emitted) or emitted[ready] != WANT_327[ready]:
                order_bad = True
                break
            ready += 1
    emitted.extend(decoder.finish())

    r.check("97-byte blocks return all completed events in order", emitted == WANT_327)
    r.check("no event is announced before its last byte", not early_bad, repr(early_bad[:3]))
    r.check("all 981 events are visible at their completing block return",
            not order_bad and ready == len(WANT_327), "ready=%d/%d" % (ready, len(WANT_327)))

    # Headline case: seed 17's first packed integer is event #2 at offset 9.
    # Prefix [:9] ends immediately after varint 54286; packed value 39771 and
    # the following 96-byte metadata field are both still unconsumed.
    first_packed_event = WANT_327[1]
    decoder = pd.StreamDecoder()
    produced = decoder.feed(WIRE_327[:first_packed_event[0]])
    r.check(
        "first packed integer is returned before packed/metadata remainder",
        first_packed_event in produced and produced == WANT_327[:2],
        "produced=%r mode=%s remaining=%d" % (produced, decoder.mode, decoder.remaining),
    )
    r.check(
        "decoder is still inside the declared packed body after first value",
        decoder.mode == pd.MODE_PACKED and decoder.remaining == 3 and decoder.pending_bytes == 0,
        decoder.__repr__(),
    )

    # The same event must not appear one byte too early, then appears exactly
    # when its terminating byte is fed.
    target_offset = first_packed_event[0]
    decoder = pd.StreamDecoder()
    early = decoder.feed(WIRE_327[:target_offset - 1])
    completing = decoder.feed(WIRE_327[target_offset - 1:target_offset])
    r.check("partially received packed value is withheld", early == WANT_327[:1], repr(early))
    r.check("packed value is returned by the completing feed", completing == [first_packed_event], repr(completing))


def test_metadata_lookalikes(r: Reporter) -> None:
    pattern = b"\x08\x0A\x12\xFF"
    r.check("canonical metadata contains tag/continuation look-alike run", pattern in WIRE_327)

    naive_tag_count = WIRE_327.count(0x08)
    r.check(
        "naive 0x08 scanning would find far more candidates than real values",
        naive_tag_count > len(WANT_327),
        "0x08 bytes=%d real events=%d" % (naive_tag_count, len(WANT_327)),
    )
    r.observe("canonical_0x08_byte_count", naive_tag_count)

    for size in (3, 7, 17, 64):
        chunks = [WIRE_327[pos:pos + size] for pos in range(0, len(WIRE_327), size)]
        r.check("canonical look-alike metadata stays opaque at chunk=%d" % size,
                pd.decode_chunks(chunks) == WANT_327)

    whole = pd.decode(LOOKALIKE_WIRE)
    byte_events = pd.decode_chunks(LOOKALIKE_WIRE[index:index + 1] for index in range(len(LOOKALIKE_WIRE)))
    r.check("hand-built fake tags inside metadata produce exactly 5 events",
            whole == LOOKALIKE_WANT and byte_events == LOOKALIKE_WANT,
            "events=%d" % len(whole))
    for size in (1, 2, 3, 6, 100):
        chunks = [LOOKALIKE_WIRE[pos:pos + size] for pos in range(0, len(LOOKALIKE_WIRE), size)]
        r.check("hand-built look-alike fixture chunk=%d exact" % size,
                pd.decode_chunks(chunks) == LOOKALIKE_WANT)

    r.check("independent hostile 327 replay has 981 constructed events",
            len(HOSTILE_WANT) == 981, "events=%d bytes=%d" % (len(HOSTILE_WANT), len(HOSTILE_WIRE)))
    r.check("independent hostile 327 whole decode", pd.decode(HOSTILE_WIRE) == HOSTILE_WANT)
    r.check(
        "independent hostile 327 byte-at-a-time",
        pd.decode_chunks(HOSTILE_WIRE[index:index + 1] for index in range(len(HOSTILE_WIRE)))
        == HOSTILE_WANT,
    )
    for size in (1, 4, 11, 128):
        chunks = [HOSTILE_WIRE[pos:pos + size] for pos in range(0, len(HOSTILE_WIRE), size)]
        r.check("independent hostile 327 chunk=%d exact" % size,
                pd.decode_chunks(chunks) == HOSTILE_WANT)


def test_checkpoints_and_migration(r: Reporter) -> None:
    # Every byte boundary of the headline replay: exact events plus a legal
    # checkpoint at every possible migration point.
    decoder = pd.StreamDecoder()
    emitted: list[list] = []
    checkpoint_bad: list[int] = []
    max_checkpoint = 0
    max_checkpoint_at = -1
    max_pending = 0
    for offset, byte in enumerate(WIRE_327, start=1):
        emitted.extend(decoder.feed(bytes([byte])))
        checkpoint = decoder.snapshot()
        if len(checkpoint) > max_checkpoint:
            max_checkpoint = len(checkpoint)
            max_checkpoint_at = offset
        max_pending = max(max_pending, decoder.pending_bytes)
        if len(checkpoint) > pd.MAX_STATE_BYTES:
            checkpoint_bad.append(offset)
    emitted.extend(decoder.finish())

    r.check("canonical byte-sweep event sequence exact", emitted == WANT_327)
    r.check("checkpoint at every canonical byte boundary is <=64 bytes",
            not checkpoint_bad, repr(checkpoint_bad[:5]))
    r.check("observed canonical worst checkpoint respects 64-byte cap",
            max_checkpoint <= 64,
            "worst=%d bytes at boundary %d" % (max_checkpoint, max_checkpoint_at))
    r.observe("canonical_worst_checkpoint_bytes", max_checkpoint)
    r.observe("canonical_worst_checkpoint_boundary", max_checkpoint_at)
    r.observe("canonical_max_partial_varint_bytes", max_pending)

    # Exhaustive split/hand-over sweep over a smaller complete reference replay.
    worst_small = 0
    small_bad: list[tuple] = []
    for split in range(len(WIRE_04) + 1):
        got, checkpoint, restored = migrate_at(WIRE_04, split)
        worst_small = max(worst_small, len(checkpoint))
        if (
            len(checkpoint) > 64
            or got != WANT_04
            or restored.offset != len(WIRE_04)
        ):
            small_bad.append((split, len(checkpoint), got != WANT_04, restored.offset))
    r.check(
        "every one of %d split points in 4-record replay migrates exactly" % (len(WIRE_04) + 1),
        not small_bad, repr(small_bad[:3]),
    )
    r.check("4-record exhaustive sweep worst checkpoint <=64",
            worst_small <= 64, "worst=%d" % worst_small)
    r.observe("four_record_wire_bytes", len(WIRE_04))
    r.observe("four_record_split_points", len(WIRE_04) + 1)
    r.observe("four_record_worst_checkpoint_bytes", worst_small)

    # Every internal split of representative varint widths, including 64-bit.
    varint_values = [
        0, 1, 127, 128, 16383, 16384, 2097151, 2097152,
        4294967295, 4294967296, (1 << 63) - 1, 1 << 63, (1 << 64) - 1,
    ]
    synthetic_bad: list[tuple] = []
    synthetic_splits = 0
    worst_synthetic = 0
    for value in varint_values:
        wire = b"\x08" + vint(value)
        expected = [[len(wire), ["value", value]]]
        for split in range(1, len(wire)):
            got, checkpoint, restored = migrate_at(wire, split)
            synthetic_splits += 1
            worst_synthetic = max(worst_synthetic, len(checkpoint))
            if got != expected or len(checkpoint) > 64 or restored.offset != len(wire):
                synthetic_bad.append((value, split, len(checkpoint), got))
    r.check("all synthetic varint split hand-overs reproduce value",
            not synthetic_bad, "splits=%d bad=%r" % (synthetic_splits, synthetic_bad[:3]))
    r.check("synthetic max-width hand-over state <=64",
            worst_synthetic <= 64, "worst=%d over %d splits" % (worst_synthetic, synthetic_splits))
    r.observe("synthetic_varint_split_count", synthetic_splits)
    r.observe("synthetic_worst_checkpoint_bytes", worst_synthetic)

    # Explicit canonical cuts through the first loose and packed varints.
    explicit_bad: list[tuple] = []
    explicit_sizes: dict[int, int] = {}
    for split in (2, 3, 4, 7, 8, 9, 10, 11, 12):
        got, checkpoint, restored = migrate_at(WIRE_327, split, suffix_chunk_size=3)
        explicit_sizes[split] = len(checkpoint)
        if got != WANT_327 or len(checkpoint) > 64 or restored.offset != len(WIRE_327):
            explicit_bad.append((split, len(checkpoint)))
    r.check("explicit continuation/migration cuts in canonical first record",
            not explicit_bad, "checkpoint_sizes=%r bad=%r" % (explicit_sizes, explicit_bad))
    r.observe("explicit_cut_checkpoint_sizes", explicit_sizes)

    # Deterministic sampled migrations over the full 327 replay, with arbitrary
    # suffix chunking after restoration.
    rng = random.Random(78765)
    sampled_splits = sorted({
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14,
        len(WIRE_327) // 2, len(WIRE_327) - 1,
        *(rng.randrange(1, len(WIRE_327)) for _ in range(120)),
    })
    sampled_bad: list[tuple] = []
    sampled_worst = 0
    for split in sampled_splits:
        suffix_size = rng.choice((1, 2, 3, 7, 31, 127))
        got, checkpoint, restored = migrate_at(
            WIRE_327, split, suffix_chunk_size=suffix_size
        )
        sampled_worst = max(sampled_worst, len(checkpoint))
        if got != WANT_327 or len(checkpoint) > 64 or restored.offset != len(WIRE_327):
            sampled_bad.append((split, suffix_size, len(checkpoint)))
    r.check("136 sampled full-replay migrations with chunked suffixes",
            not sampled_bad, "splits=%d worst=%d bad=%r" % (len(sampled_splits), sampled_worst, sampled_bad[:3]))
    r.observe("sampled_migration_count", len(sampled_splits))
    r.observe("sampled_migration_worst_checkpoint", sampled_worst)

    # Find a genuinely long packed/value prefix in the independent hostile
    # replay and migrate exactly while >=3 continuation bytes are held.
    probe = pd.StreamDecoder()
    hostile_head: list[list] = []
    hostile_split: int | None = None
    for offset, byte in enumerate(HOSTILE_WIRE, start=1):
        hostile_head.extend(probe.feed(bytes([byte])))
        if probe.pending_bytes >= 3 and probe.mode in (pd.MODE_PACKED, pd.MODE_VALUE):
            hostile_split = offset
            break
    r.check("hostile replay exposes a long varint migration point", hostile_split is not None)
    if hostile_split is not None:
        checkpoint = probe.snapshot()
        replacement = pd.StreamDecoder.restore(checkpoint)
        resume_at_restore = replacement.offset
        hostile_tail = replacement.feed(HOSTILE_WIRE[hostile_split:])
        hostile_tail.extend(replacement.finish())
        r.check(
            "hostile long-varint migration reproduces all 981 events",
            hostile_head + hostile_tail == HOSTILE_WANT,
            "split=%d pending=%d state=%d resume=%d" % (
                hostile_split, probe.pending_bytes, len(checkpoint), resume_at_restore,
            ),
        )
        r.check("hostile migration checkpoint <=64 and resumes at split",
                len(checkpoint) <= 64 and resume_at_restore == hostile_split,
                "state=%d bytes resume=%d split=%d" % (
                    len(checkpoint), resume_at_restore, hostile_split))
        r.observe("hostile_long_varint_split", hostile_split)
        r.observe("hostile_long_varint_checkpoint", len(checkpoint))

    # Repeated reader swaps at every seven bytes.  Each replacement starts at
    # the exact next unread segment and never sees an earlier byte slice.
    decoder = pd.StreamDecoder()
    repeated_events: list[list] = []
    pos = 0
    swaps = 0
    repeated_worst = 0
    segment_starts: list[int] = []
    state_offset_bad = False
    step = 7
    while pos < len(WIRE_327):
        reader = TrackingReader(WIRE_327, start=pos)
        chunk = reader.read(step)
        segment_starts.extend(reader.read_starts)
        repeated_events.extend(decoder.feed(chunk))
        pos += len(chunk)

        checkpoint = decoder.snapshot()
        repeated_worst = max(repeated_worst, len(checkpoint))
        decoder = pd.StreamDecoder.restore(checkpoint)
        if decoder.offset != pos:
            state_offset_bad = True
        swaps += 1
    repeated_events.extend(decoder.finish())

    expected_swaps = (len(WIRE_327) + step - 1) // step
    r.check("repeated 7-byte reader swaps reproduce reference", repeated_events == WANT_327)
    r.check("repeated swap count matches segment count", swaps == expected_swaps,
            "swaps=%d expected=%d" % (swaps, expected_swaps))
    r.check("each new reader starts at monotonically exact segment offset",
            segment_starts == list(range(0, len(WIRE_327), step)),
            "first=%r last=%r" % (segment_starts[:3], segment_starts[-3:]))
    r.check("restored offsets track confirmed source position", not state_offset_bad)
    r.check("all repeated-swap checkpoints <=64", repeated_worst <= 64,
            "worst=%d over %d swaps" % (repeated_worst, swaps))
    r.observe("repeated_reader_swaps", swaps)
    r.observe("repeated_swap_worst_checkpoint", repeated_worst)

    # Convenience reader API and resume from a checkpoint taken inside a large
    # metadata body at byte 1000.
    reader = TrackingReader(WIRE_327)
    reader_events = pd.decode_reader(reader, chunk_size=13)
    r.check("decode_reader consumes a file-like reader exactly",
            reader_events == WANT_327 and reader.pos == len(WIRE_327),
            "reads=%d pos=%d" % (reader.read_calls, reader.pos))

    prefix_decoder = pd.StreamDecoder()
    prefix_events = prefix_decoder.feed(WIRE_327[:1000])
    prefix_checkpoint = prefix_decoder.snapshot()
    resumed_reader = TrackingReader(WIRE_327, start=1000)
    resumed_events = pd.decode_reader(
        resumed_reader, chunk_size=37, resume=prefix_checkpoint
    )
    r.check("checkpoint at offset 1000 resumes a brand-new reader correctly",
            prefix_events + resumed_events == WANT_327,
            "head=%d tail=%d state=%d" % (len(prefix_events), len(resumed_events), len(prefix_checkpoint)))
    r.check("resumed reader never starts below checkpoint resume point",
            bool(resumed_reader.read_starts) and min(resumed_reader.read_starts) >= 1000,
            "starts=%r" % resumed_reader.read_starts[:5])
    r.observe("offset_1000_checkpoint_bytes", len(prefix_checkpoint))


def test_boundaries_and_checkpoint_validation(r: Reporter) -> None:
    tiny_cases = [
        (b"", [], "empty stream"),
        (b"\x08\x07", [[2, ["value", 7]]], "single loose value"),
        (b"\x08\x00", [[2, ["value", 0]]], "zero value"),
        (b"\x0a\x00", [], "zero-length packed body"),
        (b"\x12\x03abc", [], "opaque metadata"),
        (b"\x0a\x02\x01\x02",
         [[3, ["value", 1]], [4, ["value", 2]]],
         "two packed values at true end offsets"),
        (b"\x08" + vint(300),
         [[len(b"\x08" + vint(300)), ["value", 300]]],
         "two-byte loose varint"),
    ]
    for wire, expected, label in tiny_cases:
        r.check("boundary fixture: %s" % label, pd.decode(wire) == expected,
                "got=%r" % (pd.decode(wire) if wire else []))

    reject_cases = [
        (b"\x08\x80", "loose varint cut at stream end"),
        (b"\x12\x05ab", "metadata body shorter than length"),
        (b"\x0a\x02\x80\x80\x08\x01", "packed varint crosses declared body"),
        (b"\x00", "field number zero"),
        (b"\x08" + b"\x80" * 10, "varint longer than 64-bit limit"),
        (b"\x0a\x05\x01", "packed length exceeds available body"),
    ]
    for wire, label in reject_cases:
        try:
            pd.decode(wire)
        except pd.WireError:
            r.check("malformed input rejected: %s" % label, True)
        else:
            r.check("malformed input rejected: %s" % label, False, "accepted %r" % wire)

    bad_checkpoints = [
        b"",
        b"not-a-checkpoint",
        pd.STATE_MAGIC,
        b"P7S1\x00\x00\x00",
        b"\x7f" * (pd.MAX_STATE_BYTES + 1),
        b"P7S1\x54\x6e\xff",
    ]
    for blob in bad_checkpoints:
        try:
            pd.StreamDecoder.restore(blob)
        except (pd.WireError, ValueError):
            r.check("invalid checkpoint refused (%d bytes)" % len(blob), True)
        else:
            r.check("invalid checkpoint refused (%d bytes)" % len(blob), False, blob[:12].hex())

    decoder = pd.StreamDecoder()
    decoder.feed(WIRE_327[:1234])
    checkpoint = decoder.snapshot()
    restored = pd.StreamDecoder.restore(checkpoint)
    roundtrip = restored.snapshot()
    r.check("checkpoint serialize/restore/serialize is stable",
            roundtrip == checkpoint and len(checkpoint) <= 64,
            "bytes=%d hex=%s" % (len(checkpoint), checkpoint.hex()))

    failed = pd.StreamDecoder()
    try:
        failed.feed(b"\x00")
    except pd.WireError:
        pass
    snapshot_refused = False
    feed_refused = False
    try:
        failed.snapshot()
    except pd.WireError:
        snapshot_refused = True
    try:
        failed.feed(b"")
    except pd.WireError:
        feed_refused = True
    r.check("failed decoder refuses snapshot and further input",
            snapshot_refused and feed_refused)


def test_public_cli_and_runtime_metrics(r: Reporter) -> None:
    cli_cases = [("4", "17"), ("6", "23"), ("327", "17")]
    for records, seed in cli_cases:
        started = time.perf_counter()
        process = subprocess.run(
            [sys.executable, str(HERE / "P07.py"), records, seed],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        label = "P07.py CLI records=%s seed=%s" % (records, seed)
        if process.returncode != 0:
            r.check(label + " exits zero", False, process.stderr[-500:])
            continue

        payload = json.loads(process.stdout)
        wire = base64.b64decode(payload["wire_base64"])
        events = pd.decode(wire)
        r.check(
            label + " decoded events match CLI JSON",
            events == payload["events"],
            "bytes=%d events=%d cli_ms=%.1f" % (len(wire), len(events), elapsed_ms),
        )
        if records == "327":
            r.observe("p07_cli_327_wall_ms", round(elapsed_ms, 2))
            r.observe("p07_cli_python", sys.executable)

    # Latency/throughput observation; thresholds are deliberately generous so
    # a loaded shared machine does not turn an implementation check flaky.
    decoded_once = pd.decode(WIRE_327)
    assert decoded_once == WANT_327
    runs = 10
    started = time.perf_counter()
    for _ in range(runs):
        decoded_once = pd.decode(WIRE_327)
    average_seconds = (time.perf_counter() - started) / runs
    throughput_mib_s = (len(WIRE_327) / (1024 * 1024)) / average_seconds
    r.check("327 replay repeated decode remains exact", decoded_once == WANT_327)
    r.check("327 replay average decode latency is below 100 ms",
            average_seconds < 0.100, "avg=%.3f ms" % (average_seconds * 1000))
    r.check("327 replay observed throughput is above 1 MiB/s",
            throughput_mib_s > 1.0, "%.2f MiB/s" % throughput_mib_s)
    r.observe("decode_average_ms", round(average_seconds * 1000, 4))
    r.observe("decode_throughput_mib_per_s", round(throughput_mib_s, 3))

    tracemalloc.start(10)
    streaming = pd.StreamDecoder()
    streamed_count = 0
    max_pending = 0
    for start in range(0, len(WIRE_327), 512):
        produced = streaming.feed(WIRE_327[start:start + 512])
        streamed_count += len(produced)
        max_pending = max(max_pending, streaming.pending_bytes)
    streaming.finish()
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    r.check("512-byte streaming decode count exact", streamed_count == len(WANT_327),
            "count=%d" % streamed_count)
    r.check("streaming parser retains at most one varint prefix",
            max_pending <= pd.MAX_VARINT_BYTES, "max_pending=%d" % max_pending)
    r.observe("stream_512_peak_tracemalloc_kib", round(peak_bytes / 1024, 2))
    r.observe("stream_512_max_pending_bytes", max_pending)

    # A 1 MiB opaque metadata field must be counted through length and not
    # retained or scanned as grammar.
    huge_payload = b"\x08" * (1 << 20)
    huge_metadata = b"\x12" + vint(len(huge_payload)) + huge_payload
    tracemalloc.start(10)
    huge_decoder = pd.StreamDecoder()
    huge_started = time.perf_counter()
    huge_events: list[list] = []
    for start in range(0, len(huge_metadata), 1024):
        huge_events.extend(huge_decoder.feed(huge_metadata[start:start + 1024]))
    huge_events.extend(huge_decoder.finish())
    huge_seconds = time.perf_counter() - huge_started
    _, huge_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    r.check("1 MiB opaque metadata yields no events and finishes", huge_events == [])
    r.check("1 MiB metadata streaming peak traced memory is below 128 KiB",
            huge_peak < 128 * 1024, "peak=%d bytes" % huge_peak)
    r.observe("one_mib_metadata_decode_ms", round(huge_seconds * 1000, 2))
    r.observe("one_mib_metadata_peak_tracemalloc_kib", round(huge_peak / 1024, 2))


def main() -> int:
    print("P07 streaming parser local verification")
    print("Python: %s (%s)" % (sys.version.split()[0], sys.executable))
    print("Workspace: %s" % HERE)
    print("Implementation: %s" % pd.__file__)

    reporter = Reporter()
    run_group(reporter, "1. Reference generator parity and chunk invariance", test_reference_parity)
    run_group(reporter, "2. Same-chunk visibility and packed first integer", test_incremental_visibility)
    run_group(reporter, "3. Tag look-alikes in opaque metadata", test_metadata_lookalikes)
    run_group(reporter, "4. Checkpoint <=64 bytes and reader migration", test_checkpoints_and_migration)
    run_group(reporter, "5. Boundaries, truncation and checkpoint validation", test_boundaries_and_checkpoint_validation)
    run_group(reporter, "6. Real P07 CLI and observed runtime metrics", test_public_cli_and_runtime_metrics)

    print("\n" + "=" * 78)
    print("OBSERVED METRICS")
    print("=" * 78)
    print(json.dumps(reporter.observations, ensure_ascii=False, indent=2, sort_keys=True))

    print("\nCHECKS: %d passed, %d failed (total %d)"
          % (reporter.passed, len(reporter.failures), reporter.checks))
    if reporter.failures:
        print("FAILED CHECKS:")
        for item in reporter.failures:
            print("  - %s" % item)
        print("VERIFICATION FAILED")
        return 1

    print("ALL VERIFICATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
