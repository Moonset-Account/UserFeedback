#!/usr/local/bin/python3
"""Local verification entry for the P21 index-stream task.

Required invocation (from the project root or anywhere)::

    /usr/local/bin/python3 verify.py            # full verification, exit 0/1
    /usr/local/bin/python3 verify.py --verbose  # print every passing check

What it does
------------
The published reference material ``P21.py`` is kept untouched and used as the
ground-truth generator: ``P21.skip_payload(rng, n)`` builds K/M wires whose
``Pack.events`` list records the exact ordered ``["key", name]`` events and the
absolute byte offset at which each K frame ends.  This verifier:

  1. checks ``P21.py`` is byte-identical to the published snapshot;
  2. exercises the project implementation ``index_stream.py`` one-shot, via
     many chunk segmentations (byte-at-a-time, fixed widths, random cuts,
     frame-aligned, header/payload split) and through its own CLI;
  3. cross-checks against an independent whole-buffer frame walk and against
     the exact ``P21`` event/offset rows;
  4. proves the task's truncation rule with an exhaustive sweep over *every*
     prefix cut of the canonical 16,776-byte adversarial wire: a prefix cut
     inside an M field must expose exactly the K events whose frames already
     ended (never a false event from embedded ``K``-like header bytes), and
     resuming the same parser with the remainder must recover the full truth;
  5. checks publication timing at byte granularity (a K appears exactly when
     its final frame byte arrives; idle feeds change nothing);
  6. runs hand-built boundary cases (empty stream, zero-length name, UTF-8
     names, embedded valid-looking fake K frames inside M, 65,535-byte M,
     split headers, back-to-back sessions) and malformed-input handling;
  7. runs a deterministic randomized differential fuzz of synthetic K/M
     streams with arbitrary binary and trap-pattern M payloads;
  8. runs the real ``P21.py`` CLI for several argument pairs and reports
     canonical observed values for ``P21.py 4 17``;
  9. reports scale/throughput observed values and a naive-scanner trap
     demonstration showing why length-framed skipping is required.

Only the Python standard library and the local workspace/processes are used.
A machine-readable summary is written to ``verify_report.json`` next to this
file.  Any failed check makes the process exit with status 1.
"""

from __future__ import annotations

import base64
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import traceback
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import P21  # noqa: E402  (published reference; its __main__ block is guarded)
import index_stream as ist  # noqa: E402
from index_stream import K_TYPE, M_TYPE, IndexStreamParser, ProtocolError  # noqa: E402

VERBOSE = "--verbose" in sys.argv or os.environ.get("VERIFY_VERBOSE") == "1"

#: SHA-256 of the published P21.py recorded in the task manifest.
P21_SHA256 = "cdbcb3977551217f7deedfe33ce4e591a46a66eb1df7939119fc37f9bdb9103d"
CANONICAL_ARGS = ["4", "17"]
CANONICAL_BYTES = 16776
CANONICAL_OFFSETS = [5183, 9482, 12874, 16776]
CANONICAL_NAMES = ["0", "1", "2", "3"]

CHECKS_RUN = 0
FAILURES: List[Tuple[str, str]] = []
OBSERVED: Dict[str, Any] = {}
PLANS_RUN = 0
CUTS_SWEPT = 0
BYTES_THROUGH_CHUNKS = 0


# ---------------------------------------------------------------------------
# Tiny test harness
# ---------------------------------------------------------------------------
def check(condition: bool, label: str, detail: str = "") -> bool:
    """Record one assertion.  Failures are printed immediately and collected."""
    global CHECKS_RUN
    CHECKS_RUN += 1
    if condition:
        if VERBOSE:
            print(f"  PASS  {label}")
        return True
    FAILURES.append((label, detail))
    print(f"  FAIL  {label} :: {detail}")
    return False


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def truth_from_pack(pack: Any) -> List[Tuple[int, str]]:
    """Convert P21 Pack.events to ``[(end_offset, name), ...]``."""
    rows: List[Tuple[int, str]] = []
    for offset, payload in pack.events:
        kind, name = payload
        assert kind == "key", f"unexpected P21 event kind {kind!r}"
        rows.append((int(offset), str(name)))
    return rows


def truth_from_json_events(events: Sequence[Sequence[Any]]) -> List[Tuple[int, str]]:
    return [(int(offset), str(payload[1])) for offset, payload in events]


def expected_pack_events(truth: Sequence[Tuple[int, str]]) -> List[List[Any]]:
    return [[offset, ["key", name]] for offset, name in truth]


# ---------------------------------------------------------------------------
# Independent oracle: a second, deliberately plain whole-buffer frame walk.
# It shares no parsing state with index_stream (it only slices by the same
# wire grammar stated in the prompt).
# ---------------------------------------------------------------------------
def oracle_frames(wire: bytes) -> List[Dict[str, Any]]:
    frames: List[Dict[str, Any]] = []
    pos = 0
    total = len(wire)
    while pos < total:
        if total - pos < 3:
            raise AssertionError(f"oracle: truncated 3-byte header at offset {pos}")
        type_byte = wire[pos]
        length = int.from_bytes(wire[pos + 1 : pos + 3], "little")
        payload_offset = pos + 3
        end_offset = payload_offset + length
        if end_offset > total:
            raise AssertionError(
                f"oracle: frame at {pos} type=0x{type_byte:02x} declares length "
                f"{length} but ends at {end_offset} > wire {total}"
            )
        frames.append(
            {
                "type": type_byte,
                "header_offset": pos,
                "payload_offset": payload_offset,
                "end_offset": end_offset,
                "length": length,
                "payload": wire[payload_offset:end_offset],
            }
        )
        pos = end_offset
    return frames


def oracle_k_truth(wire: bytes) -> List[Tuple[int, str]]:
    return [
        (f["end_offset"], f["payload"].decode("utf-8"))
        for f in oracle_frames(wire)
        if f["type"] == K_TYPE
    ]


def compare_keys(keys: Sequence[ist.Key], truth: Sequence[Tuple[int, str]]) -> List[str]:
    """Deep-compare decoded Key records with ``(offset, name)`` truth rows."""
    problems: List[str] = []
    if len(keys) != len(truth):
        problems.append(f"key count {len(keys)} != truth count {len(truth)}")
    for i, (key, (offset, name)) in enumerate(zip(keys, truth)):
        if key.index != i:
            problems.append(f"key[{i}].index={key.index}")
        if key.name != name:
            problems.append(f"key[{i}].name={key.name!r} != {name!r}")
        if key.end_offset != offset:
            problems.append(f"key[{i}] {name!r}: end_offset={key.end_offset} != {offset}")
        if key.header_offset + 3 + len(key.name_bytes) != key.end_offset:
            problems.append(f"key[{i}] {name!r}: frame span inconsistent")
        if key.payload_offset != key.header_offset + 3:
            problems.append(f"key[{i}] {name!r}: payload_offset inconsistent")
        if key.event() != ["key", name]:
            problems.append(f"key[{i}].event()={key.event()!r}")
    return problems


# ---------------------------------------------------------------------------
# Chunk segmentation plans and runners
# ---------------------------------------------------------------------------
def segmentation_plans(wire: bytes, seed: int, exhaustive: bool) -> List[Tuple[str, List[bytes]]]:
    length = len(wire)
    if length == 0:
        return [("empty-stream", [b""])]

    plans: List[Tuple[str, List[bytes]]] = [
        ("byte-at-a-time", [wire[i : i + 1] for i in range(length)])
    ]
    for width in range(1, 17 if exhaustive else 13):
        plans.append(
            (f"fixed-width-{width}", [wire[i : i + width] for i in range(0, length, width)])
        )

    rng = random.Random(seed)
    random_rounds = 90 if exhaustive else 24
    max_cuts = min(40, length - 1)
    for round_idx in range(random_rounds):
        cuts: List[int] = []
        if max_cuts >= 1:
            cut_count = rng.randrange(1, max_cuts + 1)
            cuts = sorted(rng.sample(range(1, length), cut_count))
        chunks: List[bytes] = []
        start = 0
        for cut in cuts:
            chunks.append(wire[start:cut])
            start = cut
        chunks.append(wire[start:])
        plans.append((f"random-cuts-{round_idx:03d}", chunks))

    frames = oracle_frames(wire)
    plans.append(
        (
            "frame-aligned",
            [wire[f["header_offset"] : f["end_offset"]] for f in frames],
        )
    )
    header_payload: List[bytes] = []
    for frame in frames:
        header_payload.append(wire[frame["header_offset"] : frame["payload_offset"]])
        header_payload.append(frame["payload"])
    plans.append(("header-payload-split", header_payload))
    return plans


def run_plan(chunks: Sequence[bytes]) -> Tuple[IndexStreamParser, List[List[int]]]:
    """Run one segmentation through a fresh parser; return parser and fire map."""
    global BYTES_THROUGH_CHUNKS
    parser = IndexStreamParser()
    returned: List[ist.Key] = []
    fire_offsets_per_call: List[List[int]] = []
    for chunk in chunks:
        BYTES_THROUGH_CHUNKS += len(chunk)
        newly = parser.feed(chunk)
        fire_offsets_per_call.append([key.end_offset for key in newly])
        returned.extend(newly)
    tail = parser.finish(strict=True)
    if tail:
        raise AssertionError(f"finish(strict=True) unexpectedly returned {tail!r}")
    if [key.index for key in returned] != [key.index for key in parser.keys]:
        raise AssertionError("feed() return stream diverged from append-only key log")
    return parser, fire_offsets_per_call


def check_segmentations(
    wire: bytes, truth: Sequence[Tuple[int, str]], seed: int, label: str, exhaustive: bool
) -> int:
    global PLANS_RUN
    plans = segmentation_plans(wire, seed, exhaustive)
    failures: List[str] = []
    expected_rows = expected_pack_events(truth)
    for plan_name, chunks in plans:
        PLANS_RUN += 1
        try:
            parser, _fire = run_plan(chunks)
            problems = compare_keys(parser.keys, truth)
            if parser.pack_events() != expected_rows:
                problems.append("pack_events() differs from P21 event rows")
        except Exception as exc:  # noqa: BLE001 - recorded as a plan failure
            failures.append(f"[{plan_name}] raised {type(exc).__name__}: {exc}")
            continue
        if problems:
            failures.append(f"[{plan_name}] {'; '.join(problems[:3])}")
    check(
        not failures,
        f"{label}: {len(plans)} chunk-segmentation plans all reproduce truth",
        "; ".join(failures[:3])[:1200],
    )
    if VERBOSE:
        for plan_name, _chunks in plans:
            print(f"    plan {plan_name}: ok")
    return len(plans)


# ---------------------------------------------------------------------------
# Publication timing (results must appear before end of stream)
# ---------------------------------------------------------------------------
def check_timing(wire: bytes, truth: Sequence[Tuple[int, str]], label: str) -> None:
    problems: List[str] = []

    for idx, (offset, name) in enumerate(truth):
        # Prefix ending exactly at the K frame's last byte: the event is out.
        parser = IndexStreamParser()
        newly = parser.feed(wire[:offset])
        if not any(key.end_offset == offset and key.name == name for key in newly):
            problems.append(f"{name}@{offset}: not returned by feed(wire[:{offset}])")
        if [(k.end_offset, k.name) for k in parser.keys] != list(truth[: idx + 1]):
            problems.append(f"{name}@{offset}: prefix exposed wrong key sequence")
        before = len(parser.keys)
        if parser.feed(b"") != [] or len(parser.keys) != before:
            problems.append(f"{name}@{offset}: empty/idle feed changed visibility")

        # One byte shorter: the final frame byte has not arrived yet.
        if offset > 0:
            short = IndexStreamParser()
            short.feed(wire[: offset - 1])
            if [(k.end_offset, k.name) for k in short.keys] != list(truth[:idx]):
                problems.append(f"{name}@{offset}: visible one byte before frame end")

    # Single byte-at-a-time pass: each event must fire on its exact end byte.
    stepper = IndexStreamParser()
    fired_at: Dict[int, int] = {}
    for pos in range(1, len(wire) + 1):
        for key in stepper.feed(wire[pos - 1 : pos]):
            fired_at[key.end_offset] = pos
    if [(k.end_offset, k.name) for k in stepper.keys] != list(truth):
        problems.append("byte-stepped final key sequence differs from truth")
    for offset, name in truth:
        if fired_at.get(offset) != offset:
            problems.append(
                f"{name}@{offset}: byte-step fired at position {fired_at.get(offset)}"
            )

    check(
        not problems,
        f"{label}: publication timing exact for all {len(truth)} K ends "
        "(prefix boundary, minus-one-byte, idle, byte-step)",
        "; ".join(problems[:5])[:1200],
    )


# ---------------------------------------------------------------------------
# Exhaustive truncation sweep over every prefix cut of a wire
# ---------------------------------------------------------------------------
def check_cut_sweep(
    wire: bytes, truth: Sequence[Tuple[int, str]], label: str
) -> None:
    global CUTS_SWEPT
    problems: List[str] = []
    started = time.perf_counter()
    total = len(wire)

    for cut in range(total + 1):
        CUTS_SWEPT += 1
        parser = IndexStreamParser()
        prefix_new = parser.feed(wire[:cut])

        expected_prefix = [row for row in truth if row[0] <= cut]
        got_prefix = [(k.end_offset, k.name) for k in parser.keys]
        if got_prefix != expected_prefix:
            problems.append(
                f"cut={cut}: prefix keys {got_prefix!r} != expected {expected_prefix!r}"
            )
            break
        if any(k.end_offset > cut for k in prefix_new):
            problems.append(f"cut={cut}: a feed returned an event ending after the cut")
            break

        # The same session continues with the remainder (truncation is not fatal).
        resumed_new = parser.feed(wire[cut:])
        if [(k.end_offset, k.name) for k in parser.keys] != list(truth):
            problems.append(f"cut={cut}: resuming did not recover the full truth")
            break
        expected_tail = [row for row in truth if row[0] > cut]
        if [(k.end_offset, k.name) for k in resumed_new] != expected_tail:
            problems.append(
                f"cut={cut}: resume emitted {[(k.end_offset, k.name) for k in resumed_new]!r} "
                f"!= tail {expected_tail!r}"
            )
            break

    elapsed = time.perf_counter() - started
    check(
        not problems,
        f"{label}: exhaustive sweep over {total + 1} prefix cuts — no false events "
        "inside truncated M, exact recovery on resume",
        "; ".join(problems[:5])[:1500],
    )
    OBSERVED.setdefault("cut_sweeps", []).append(
        {"label": label, "wire_bytes": total, "cuts": total + 1, "seconds": round(elapsed, 3)}
    )


# ---------------------------------------------------------------------------
# Hand-built boundary cases
# ---------------------------------------------------------------------------
def build_hand_cases() -> List[Tuple[str, bytes, List[Tuple[int, str]]]]:
    # Adversarial M whose payload repeats the exact P21 trap pattern and also
    # contains a complete, syntactically valid fake K frame.
    trap_m = (
        b"K\x02xxM\x00\xff" * 5
        + b"K\xff\xff"
        + b"M\x00\x00"
        + ist.frame(K_TYPE, b"hello-fake")
    )
    adversarial_m_wire = ist.frame(M_TYPE, trap_m)

    # M containing an embedded valid-looking K header with a real small length
    # (the exact "header bytes identical to K" hazard), flanked by the P21
    # oversized fake header pattern; then two real K fields, the second a
    # 3-byte UTF-8 name.  Literal offsets were computed from the framing:
    #   M1 frame [0,24); K 'a' frame [24,28); M2 frame [28,41); K '名' [41,47).
    embedded_fake = ist.frame(K_TYPE, b"hello")  # 8 bytes at M-payload offset 13
    mixed_m1 = b"K\x02x" + b"xxM\x00\xff" * 2 + embedded_fake
    mixed_wire = (
        ist.frame(M_TYPE, mixed_m1)
        + ist.frame(K_TYPE, b"a")
        + ist.frame(M_TYPE, b"X" * 10)
        + ist.frame(K_TYPE, "名".encode("utf-8"))
    )
    assert len(mixed_wire) == 47

    # Maximum-width M payload (65535) carrying trap bytes, then a real K.
    big_m_payload = b"K\x02x" * 100 + b"\x00" * (0xFFFF - 300)
    big_wire = ist.frame(M_TYPE, big_m_payload) + ist.frame(K_TYPE, b"last")
    assert len(big_wire) == 65545

    return [
        ("empty stream", b"", []),
        ("M-only with embedded K-like headers", adversarial_m_wire, []),
        ("single K, one-byte name", b"K\x01\x000", [(4, "0")]),
        ("K with zero-length name", b"K\x00\x00", [(3, "")]),
        (
            "K-M-K with embedded fake K frames and UTF-8 name",
            mixed_wire,
            [(28, "a"), (47, "名")],
        ),
        ("65535-byte M with traps then K", big_wire, [(65545, "last")]),
        ("K header and payload split to bytes", b"K\x01\x00z", [(4, "z")]),
        (
            "K name containing spaces and punctuation",
            ist.frame(K_TYPE, b"sample name #42"),
            [(3 + len(b"sample name #42"), "sample name #42")],
        ),
    ]


def check_handcrafted() -> Tuple[bytes, bytes]:
    section("Hand-built boundary cases")
    cases = build_hand_cases()
    problems: List[str] = []
    trap_wire = None
    mixed_wire = None
    big_wire = None

    for label, wire, expected in cases:
        if label.startswith("M-only"):
            trap_wire = wire
        if label.startswith("K-M-K"):
            mixed_wire = wire
        if label.startswith("65535"):
            big_wire = wire

        try:
            one_shot = ist.parse_index_stream(wire)
            probs = compare_keys(one_shot, expected)
            if ist.parse_pack_events(wire) != expected_pack_events(expected):
                probs.append("parse_pack_events() literal rows mismatch")
            byte_split = ist.decode_chunks([wire[i : i + 1] for i in range(len(wire))])
            probs += [f"byte-split: {p}" for p in compare_keys(byte_split, expected)]

            # Every two-way cut for small wires; curated cuts for the big one.
            if len(wire) <= 400:
                for cut in range(1, len(wire)):
                    parser = IndexStreamParser()
                    parser.feed(wire[:cut])
                    parser.feed(wire[cut:])
                    cut_probs = compare_keys(parser.keys, expected)
                    if cut_probs:
                        probs.append(f"two-way cut@{cut}: {cut_probs[0]}")
                        break
            else:
                for cut in [3, 4, 100, 2503, 300, len(wire) - 8, len(wire) - 1]:
                    parser = IndexStreamParser()
                    parser.feed(wire[:cut])
                    parser.feed(wire[cut:])
                    cut_probs = compare_keys(parser.keys, expected)
                    if cut_probs:
                        probs.append(f"big-wire cut@{cut}: {cut_probs[0]}")
                        break
        except Exception as exc:  # noqa: BLE001
            probs = [f"raised {type(exc).__name__}: {exc}"]

        check(
            not probs,
            f"hand case: {label} ({len(wire)} bytes, {len(expected)} K)",
            "; ".join(probs[:4])[:1200],
        )

    # Malformed / truncation handling.
    malformed_problems: List[str] = []
    try:
        ist.parse_index_stream(ist.frame(b"X", b"data"))
        malformed_problems.append("unknown type X did not raise")
    except ProtocolError:
        pass
    except Exception as exc:  # noqa: BLE001
        malformed_problems.append(f"unknown type raised {type(exc).__name__}: {exc}")

    truncated_k = b"K\x05\x00abc"  # declares 5 name bytes, only 3 present
    try:
        ist.parse_index_stream(truncated_k)
        malformed_problems.append("strict parse of truncated K did not raise")
    except ProtocolError:
        pass
    except Exception as exc:  # noqa: BLE001
        malformed_problems.append(f"truncated K raised {type(exc).__name__}: {exc}")

    # Lenient streaming: a truncated K emits nothing, then resumes and completes.
    parser = IndexStreamParser()
    early = parser.feed(truncated_k)
    if early or parser.names != []:
        malformed_problems.append(f"truncated K produced early events: {parser.names}")
    if parser.finish() != []:
        malformed_problems.append("lenient finish() returned events for truncated K")
    completed = parser.feed(b"de")
    if [k.name for k in completed] != ["abcde"] or parser.names != ["abcde"]:
        malformed_problems.append(f"resume of truncated K failed: {parser.names}")

    # A truncated 3-byte header is buffered, not an error during feed.
    header_only = IndexStreamParser()
    if header_only.feed(b"K\x01") != [] or header_only.finish() != []:
        malformed_problems.append("partial header mishandled")
    try:
        header_only.finish(strict=True)
        malformed_problems.append("strict finish on partial header did not raise")
    except ProtocolError:
        pass

    check(not malformed_problems, "protocol/truncation error handling",
          "; ".join(malformed_problems)[:1200])
    assert trap_wire is not None and mixed_wire is not None and big_wire is not None
    return trap_wire, mixed_wire


# ---------------------------------------------------------------------------
# Deterministic randomized differential fuzz against the independent oracle
# ---------------------------------------------------------------------------
FUZZ_TRAP_PATTERNS = [
    b"K\x02xxM\x00\xff",
    ist.frame(K_TYPE, b"hello-fake"),
    b"K\xff\xff",
    b"K\x00\x00",
    b"\x00K\x01\x00x",
    b"MK\x03\x00abc",
    bytes(range(256)) * 2,
    b"\xff" * 64,
]


def check_random_fuzz() -> None:
    section("Randomized differential fuzz (synthetic K/M streams)")
    rng = random.Random(78772)
    trials = 120
    problems: List[str] = []
    total_bytes = 0

    for trial in range(trials):
        parts: List[bytes] = []
        expected: List[Tuple[int, str]] = []
        for _field in range(rng.randrange(1, 10)):
            if rng.random() < 0.45:
                style = rng.randrange(3)
                if style == 0:
                    name = f"k{trial}-{len(parts)}"
                    payload = name.encode("utf-8")
                elif style == 1:
                    name = rng.choice(["alpha", "名", "样本", "x" * rng.randrange(0, 120)])
                    payload = name.encode("utf-8")
                else:
                    name = f"名称-{rng.randrange(0, 10**6)}"
                    payload = name.encode("utf-8")
                parts.append(ist.frame(K_TYPE, payload))
                expected.append((sum(len(part) for part in parts), name))
            else:
                kind = rng.randrange(5)
                if kind == 0:
                    payload = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 3000)))
                elif kind == 1:
                    base = rng.choice(FUZZ_TRAP_PATTERNS)
                    payload = (base * rng.randrange(1, 25))[: rng.randrange(0, 4000)]
                elif kind == 2:
                    payload = b"".join(
                        rng.choice(FUZZ_TRAP_PATTERNS) for _ in range(rng.randrange(1, 40))
                    )
                elif kind == 3:
                    payload = bytes([K_TYPE]) * rng.randrange(0, 300)
                else:
                    payload = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 1200)))
                parts.append(ist.frame(M_TYPE, payload))

        wire = b"".join(parts)
        total_bytes += len(wire)
        try:
            if oracle_k_truth(wire) != expected:
                problems.append(f"trial {trial}: independent oracle/build offset mismatch")
                break
            if [(k.end_offset, k.name) for k in ist.parse_index_stream(wire)] != expected:
                problems.append(f"trial {trial}: one-shot result differs from oracle")
                break

            if len(wire) > 2:
                max_cuts = min(30, len(wire) - 1)
                cut_count = rng.randrange(1, max_cuts + 1) if max_cuts >= 1 else 0
                cuts = (
                    sorted(rng.sample(range(1, len(wire)), cut_count)) if cut_count else []
                )
            else:
                cuts = []
            chunks: List[bytes] = []
            start = 0
            for cut in cuts:
                chunks.append(wire[start:cut])
                start = cut
            chunks.append(wire[start:])
            parser = IndexStreamParser()
            for chunk in chunks:
                parser.feed(chunk)
            if [(k.end_offset, k.name) for k in parser.keys] != expected:
                problems.append(f"trial {trial}: random-chunk result differs")
                break

            if len(wire) <= 8000:
                byte_stream = ist.decode_chunks(
                    [wire[i : i + 1] for i in range(len(wire))]
                )
                if [(k.end_offset, k.name) for k in byte_stream] != expected:
                    problems.append(f"trial {trial}: byte-at-a-time result differs")
                    break

            if len(wire) <= 250:
                for cut in range(1, len(wire)):
                    small = IndexStreamParser()
                    small.feed(wire[:cut])
                    small.feed(wire[cut:])
                    if [(k.end_offset, k.name) for k in small.keys] != expected:
                        problems.append(f"trial {trial}: two-way cut@{cut} differs")
                        break
                if problems:
                    break
        except Exception as exc:  # noqa: BLE001
            problems.append(f"trial {trial}: raised {type(exc).__name__}: {exc}")
            break

    check(
        not problems,
        f"{trials} randomized adversarial streams match the independent oracle under "
        "one-shot/random-chunk/byte-split/two-way-cut decoding",
        "; ".join(problems[:5])[:1500],
    )
    OBSERVED["random_fuzz"] = {
        "trials": trials,
        "seed": 78772,
        "total_wire_bytes": total_bytes,
    }


# ---------------------------------------------------------------------------
# Reference matrix driven by the published P21 generator
# ---------------------------------------------------------------------------
def check_reference_matrix() -> Tuple[bytes, List[Tuple[int, str]]]:
    section("Reference matrix against P21.skip_payload (published oracle)")
    seeds = [17, 1, 2, 42, 20261212]
    counts = [0, 1, 2, 4, 9]
    cases = 0
    plans_total = 0
    canonical_wire = b""
    canonical_truth: List[Tuple[int, str]] = []
    started = time.perf_counter()

    matrix_observed: List[Dict[str, Any]] = []
    for seed in seeds:
        for n_records in counts:
            pack = P21.skip_payload(random.Random(seed), n_records)
            wire = bytes(pack.data)
            truth = truth_from_pack(pack)
            label = f"seed={seed} n={n_records} bytes={len(wire)} K={len(truth)}"
            cases += 1
            print(f"  case {label}")

            # The exact P21 event rows must be reproduced verbatim.
            exact = ist.parse_pack_events(wire) == list(pack.events)
            check(exact, f"{label}: parse_pack_events() == P21 Pack.events exactly",
                  f"got {ist.parse_pack_events(wire)[:2]}")

            one_shot = ist.parse_index_stream(wire)
            probs = compare_keys(one_shot, truth)
            oracle_rows = oracle_k_truth(wire)
            if oracle_rows != truth:
                probs.append(f"independent oracle {oracle_rows} != P21 truth {truth}")
            check(not probs, f"{label}: one-shot parser == P21 events == independent oracle",
                  "; ".join(probs[:4])[:1200])

            check_timing(wire, truth, label)
            exhaustive = (seed == 17 and n_records in (4, 9)) or (seed == 42 and n_records == 9)
            plans_total += check_segmentations(
                wire, truth, seed * 1000 + n_records + 7, label, exhaustive
            )

            matrix_observed.append(
                {"seed": seed, "records": n_records, "wire_bytes": len(wire), "keys": len(truth)}
            )
            if seed == 17 and n_records == 4:
                canonical_wire = wire
                canonical_truth = truth

    elapsed = time.perf_counter() - started
    OBSERVED["matrix"] = {
        "cases": cases,
        "segmentation_plan_executions_total": PLANS_RUN,
        "plans_built_in_matrix_calls": plans_total,
        "bytes_fed_through_chunk_runners": BYTES_THROUGH_CHUNKS,
        "seconds": round(elapsed, 3),
        "cases_detail": matrix_observed,
    }
    print(f"  matrix done: {cases} cases, {PLANS_RUN} plan executions, {elapsed:.2f}s")
    assert canonical_wire and canonical_truth == list(zip(CANONICAL_OFFSETS, CANONICAL_NAMES))
    return canonical_wire, canonical_truth


# ---------------------------------------------------------------------------
# The prompt's core scenario: truncation inside M and immediate K readability
# ---------------------------------------------------------------------------
def check_truncation_scenarios(canonical_wire: bytes, canonical_truth: List[Tuple[int, str]]) -> None:
    section("Truncation-in-M and immediate block readability")

    check_cut_sweep(canonical_wire, canonical_truth, "canonical P21 4/17 adversarial wire")

    frames = oracle_frames(canonical_wire)
    m0 = next(f for f in frames if f["type"] == M_TYPE)
    k0 = next(f for f in frames if f["type"] == K_TYPE)
    assert m0["header_offset"] == 0 and k0["header_offset"] == 5179

    # Choose a cut deep inside the first M payload (contains many fake K headers).
    cut = m0["payload_offset"] + 2500
    assert m0["payload_offset"] < cut < m0["end_offset"]
    problems: List[str] = []

    # Block A: prefix ending mid-M.  Nothing may be published.
    parser = IndexStreamParser()
    block_a = canonical_wire[:cut]
    emitted_a = parser.feed(block_a)
    if emitted_a or parser.names != []:
        problems.append(f"mid-M prefix emitted {parser.names}")

    # Block B: M tail + the COMPLETE following K frame in the same block.
    block_b = canonical_wire[cut : k0["end_offset"]]
    emitted_b = parser.feed(block_b)
    if [(k.end_offset, k.name) for k in emitted_b] != [(5183, "0")]:
        problems.append(f"block B did not immediately yield K0: {[(k.end_offset,k.name) for k in emitted_b]}")
    if parser.names != ["0"]:
        problems.append(f"parser names after block B: {parser.names}")

    # Remaining blocks yield K1..K3 without any end-of-stream waiting.
    parser.feed(canonical_wire[k0["end_offset"] :])
    if [(k.end_offset, k.name) for k in parser.keys] != canonical_truth:
        problems.append("remainder did not recover canonical truth")

    check(
        not problems,
        "mid-M cut + block containing M-tail and complete K: K is returned by that "
        "block's feed call (not at stream end)",
        "; ".join(problems)[:1200],
    )

    # Finer block split: M tail alone -> silence; K header+all but last byte ->
    # silence; the final name byte -> the event fires exactly then.
    fine = IndexStreamParser()
    fine.feed(canonical_wire[:cut])
    if fine.feed(canonical_wire[cut : m0["end_offset"]]) != []:
        problems.append("M tail block produced an event")
    k_frame = canonical_wire[m0["end_offset"] : k0["end_offset"]]
    if fine.feed(k_frame[:-1]) != []:
        problems.append("K frame minus final byte produced an event")
    last = fine.feed(k_frame[-1:])
    if [(k.end_offset, k.name) for k in last] != [(5183, "0")]:
        problems.append(f"final K byte did not fire K0: {last}")
    check(not problems, "finer blocks: event fires on the K frame's final byte",
          "; ".join(problems)[:1200])

    # Fixed-size 512-byte network blocks: each K fires in the block holding its
    # last byte, and the global order is unchanged.
    block_size = 512
    blocked = IndexStreamParser()
    fire_block: Dict[int, int] = {}
    for block_index, start in enumerate(range(0, len(canonical_wire), block_size), start=1):
        chunk = canonical_wire[start : start + block_size]
        for key in blocked.feed(chunk):
            fire_block[key.end_offset] = block_index
    expected_block = {
        off: (off - 1) // block_size + 1 for off, _name in canonical_truth
    }
    if fire_block != expected_block or blocked.names != CANONICAL_NAMES:
        check(
            False,
            "512-byte block transport: firing block matches last-byte block",
            f"fire={fire_block} expected={expected_block} names={blocked.names}",
        )
    else:
        check(True, "512-byte block transport: each K fires in its last-byte block",
              json.dumps(fire_block))

    # Consecutive sessions on one long-lived parser: two independent P21 wires
    # concatenated; offsets of the second session shift by the first wire length.
    section("Consecutive sessions")
    pack_a = P21.skip_payload(random.Random(17), 3)
    pack_b = P21.skip_payload(random.Random(99), 2)
    wire_a, wire_b = bytes(pack_a.data), bytes(pack_b.data)
    truth_a = truth_from_pack(pack_a)
    truth_b = truth_from_pack(pack_b)
    shifted_b = [(off + len(wire_a), name) for off, name in truth_b]
    combined_truth = truth_a + shifted_b

    session_parser = IndexStreamParser()
    new_a = session_parser.feed(wire_a)
    if [(k.end_offset, k.name) for k in session_parser.keys] != truth_a or not new_a:
        check(False, "session A results appear before session B bytes",
              f"got {session_parser.names}")
    else:
        check(True, "session A results appear before session B bytes (no end wait)")
    for i in range(0, len(wire_b), 37):
        session_parser.feed(wire_b[i : i + 37])
    session_ok = [(k.end_offset, k.name) for k in session_parser.keys] == combined_truth
    check(
        session_ok,
        "two consecutive sessions concatenated on one parser: order + shifted offsets",
        f"got {[(k.end_offset, k.name) for k in session_parser.keys]}",
    )
    check(
        ist.parse_keys(wire_a + wire_b) == [name for _off, name in combined_truth],
        "one-shot concatenated sessions yield ordered names across the boundary",
    )
    check(
        ist.parse_keys(wire_a) == [n for _o, n in truth_a]
        and ist.parse_keys(wire_b) == [n for _o, n in truth_b],
        "two fresh parsers handle independent sessions",
    )


# ---------------------------------------------------------------------------
# Naive scanner trap demonstration (observed evidence, not a requirement
# implementation)
# ---------------------------------------------------------------------------
def naive_k_scan(wire: bytes) -> List[Tuple[int, bytes]]:
    """Baseline buggy strategy: trust every K byte as a field start."""
    candidates: List[Tuple[int, bytes]] = []
    i = 0
    while i + 3 <= len(wire):
        if wire[i] == K_TYPE:
            length = int.from_bytes(wire[i + 1 : i + 3], "little")
            if i + 3 + length <= len(wire):
                candidates.append((i, wire[i + 3 : i + 3 + length]))
        i += 1
    return candidates


def check_trap_demonstration(trap_wire: bytes, mixed_wire: bytes, canonical_wire: bytes) -> None:
    section("Embedded-header trap demonstration (naive scanner vs framing parser)")

    naive_mixed = naive_k_scan(mixed_wire)
    naive_names = [payload.decode("utf-8", "replace") for _off, payload in naive_mixed]
    trap_caught = any(payload == b"hello" for _off, payload in naive_mixed)
    check(
        trap_caught,
        "trap is real: a naive K-byte scanner invents the embedded fake 'hello' K event",
        f"naive candidates={naive_names}",
    )
    check(
        ist.parse_keys(mixed_wire) == ["a", "名"],
        "framing parser ignores the embedded fake header and returns only real Ks",
        f"parser names={ist.parse_keys(mixed_wire)}",
    )

    frames = oracle_frames(canonical_wire)
    m_ranges = [
        (f["payload_offset"], f["end_offset"]) for f in frames if f["type"] == M_TYPE
    ]
    k_byte_positions = [i for i, byte in enumerate(canonical_wire) if byte == K_TYPE]
    embedded_k_positions = [
        i for i in k_byte_positions if any(start <= i < end for start, end in m_ranges)
    ]
    naive_canonical = naive_k_scan(canonical_wire)
    OBSERVED["trap_analysis_canonical_4_17"] = {
        "wire_bytes": len(canonical_wire),
        "total_K_byte_occurrences": len(k_byte_positions),
        "K_header_bytes_inside_M_payloads": len(embedded_k_positions),
        "real_K_field_headers": sum(1 for f in frames if f["type"] == K_TYPE),
        "naive_scanner_plausible_candidates": len(naive_canonical),
        "naive_candidate_offsets": [off for off, _p in naive_canonical][:20],
    }
    print(
        "     canonical trap counts: "
        f"{len(k_byte_positions)} raw 'K' bytes, {len(embedded_k_positions)} inside M "
        f"payloads, 4 real K headers; naive plausible candidates="
        f"{len(naive_canonical)}"
    )
    check(
        len(embedded_k_positions) > 100,
        "canonical P21 wire contains hundreds of K-like header bytes inside M",
        f"embedded={len(embedded_k_positions)}",
    )
    check(
        ist.parse_keys(canonical_wire) == CANONICAL_NAMES,
        "canonical wire parsed to exactly the four ordered names",
    )


# ---------------------------------------------------------------------------
# Real CLI runs of the published reference and of the project CLI
# ---------------------------------------------------------------------------
def check_real_cli(canonical_wire: bytes, canonical_truth: List[Tuple[int, str]]) -> None:
    section("Real process runs: P21.py CLI and index_stream.py CLI")
    cli_observed: List[Dict[str, Any]] = []

    for args in [["4", "17"], ["0", "1"], ["1", "1"], ["10", "7"], ["20", "123"]]:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "P21.py"), *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if not check(proc.returncode == 0, f"P21.py {' '.join(args)} exits 0",
                     proc.stderr.strip()[-500:]):
            continue
        doc = json.loads(proc.stdout.strip())
        wire = base64.b64decode(doc["wire_base64"])
        truth = truth_from_json_events(doc["events"])
        problems = compare_keys(ist.parse_index_stream(wire), truth)
        check(
            not problems,
            f"P21.py {' '.join(args)} JSON output reproduced by index_stream",
            "; ".join(problems[:4])[:800],
        )
        cli_observed.append(
            {
                "args": args,
                "wire_bytes": len(wire),
                "offsets": [off for off, _name in truth],
                "names": [name for _off, name in truth],
            }
        )
        print(f"     P21.py {' '.join(args)} -> {cli_observed[-1]}")

    canon = cli_observed[0] if cli_observed else {}
    check(
        canon.get("wire_bytes") == CANONICAL_BYTES
        and canon.get("offsets") == CANONICAL_OFFSETS
        and canon.get("names") == CANONICAL_NAMES,
        "canonical observed values for `P21.py 4 17` match the recorded reference",
        json.dumps(canon, ensure_ascii=False),
    )

    # Project CLI on the canonical raw wire via a real subprocess.
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".bin", delete=False) as handle:
            handle.write(canonical_wire)
            tmp_path = handle.name
        proc = subprocess.run(
            [sys.executable, str(ROOT / "index_stream.py"), tmp_path],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        check(proc.returncode == 0, "index_stream.py <wire> exits 0",
              proc.stderr.strip()[-500:])
        report = json.loads(proc.stdout.strip())
        check(report.get("ok") is True, "index_stream.py CLI reports ok=true", proc.stdout[:300])
        check(
            report.get("events") == expected_pack_events(canonical_truth),
            "index_stream.py CLI JSON events equal P21 Pack.events",
            f"got {str(report.get('events'))[:300]}",
        )
        OBSERVED["project_cli_canonical"] = {
            "command": [sys.executable, "index_stream.py", "<raw-wire>"],
            "keys": report.get("keys"),
            "event_count": len(report.get("events", [])),
        }
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    OBSERVED["p21_cli_runs"] = cli_observed


# ---------------------------------------------------------------------------
# Scale / runtime observations
# ---------------------------------------------------------------------------
def check_scale() -> None:
    section("Scale and throughput observations")
    pack = P21.skip_payload(random.Random(20261212), 400)
    wire = bytes(pack.data)
    truth = truth_from_pack(pack)

    t0 = time.perf_counter()
    one_shot = ist.parse_index_stream(wire)
    one_shot_s = time.perf_counter() - t0
    problems = compare_keys(one_shot, truth)
    check(not problems and len(one_shot) == 400,
          "scale: 400-record wire one-shot matches P21 truth",
          "; ".join(problems[:3])[:600])

    t0 = time.perf_counter()
    blocked = ist.decode_chunks([wire[i : i + 4096] for i in range(0, len(wire), 4096)])
    blocked_s = time.perf_counter() - t0
    check(not compare_keys(blocked, truth), "scale: 4 KiB block streaming matches truth")

    t0 = time.perf_counter()
    byte_stream = ist.decode_chunks([wire[i : i + 1] for i in range(len(wire))])
    byte_s = time.perf_counter() - t0
    check(not compare_keys(byte_stream, truth), "scale: byte-at-a-time streaming matches truth")

    mib = len(wire) / (1024 * 1024)
    OBSERVED["scale_400"] = {
        "wire_bytes": len(wire),
        "keys": len(truth),
        "one_shot_seconds": round(one_shot_s, 4),
        "block_4KiB_seconds": round(blocked_s, 4),
        "byte_at_a_time_seconds": round(byte_s, 4),
        "one_shot_MiB_per_s": round(mib / one_shot_s, 1) if one_shot_s else None,
        "byte_at_a_time_MiB_per_s": round(mib / byte_s, 2) if byte_s else None,
    }
    print(
        f"     wire={len(wire)} bytes ({mib:.2f} MiB); one-shot {one_shot_s:.4f}s; "
        f"4KiB blocks {blocked_s:.4f}s; byte-at-a-time {byte_s:.4f}s "
        f"({mib / byte_s:.1f} MiB/s)"
    )
    check(one_shot_s < 2.0, "one-shot runtime within generous 2s bound", f"{one_shot_s:.3f}s")
    check(byte_s < 15.0, "byte-at-a-time runtime within generous 15s bound", f"{byte_s:.3f}s")


def check_reference_material() -> None:
    section("Reference material and environment")
    p21_path = ROOT / "P21.py"
    check(p21_path.is_file(), "P21.py reference material present in project root")
    digest = sha256(p21_path.read_bytes()).hexdigest()
    check(
        digest == P21_SHA256,
        "P21.py preserved byte-identical to the published随题 snapshot",
        f"sha256={digest}",
    )
    source = p21_path.read_text(encoding="utf-8")
    check("def skip_payload" in source and "wire_base64" in source,
          "P21.py exposes skip_payload generator and wire_base64 CLI")
    OBSERVED["environment"] = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "workspace_root": str(ROOT),
        "p21_sha256": digest,
        "verbose": VERBOSE,
    }
    print(f"     python {sys.version.split()[0]} at {sys.executable}")
    print(f"     root {ROOT}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    print("P21 index-stream verification")
    print(f"invocation: {sys.executable} verify.py  (verbose={VERBOSE})")
    started = time.perf_counter()
    canonical_wire = b""
    canonical_truth: List[Tuple[int, str]] = []
    trap_wire = mixed_wire = b""

    try:
        check_reference_material()
        trap_wire, mixed_wire = check_handcrafted()
        check_random_fuzz()
        canonical_wire, canonical_truth = check_reference_matrix()
        check_truncation_scenarios(canonical_wire, canonical_truth)
        check_trap_demonstration(trap_wire, mixed_wire, canonical_wire)
        check_real_cli(canonical_wire, canonical_truth)
        check_scale()
    except Exception:  # noqa: BLE001 - harness crash must fail loudly
        print("\n!!! verify harness raised an unexpected exception:")
        traceback.print_exc()
        FAILURES.append(("harness-exception", traceback.format_exc()))

    elapsed = time.perf_counter() - started
    OBSERVED["totals"] = {
        "checks_recorded": CHECKS_RUN,
        "failures": len(FAILURES),
        "segmentation_plan_executions": PLANS_RUN,
        "prefix_cuts_swept": CUTS_SWEPT,
        "bytes_fed_through_chunk_runners": BYTES_THROUGH_CHUNKS,
        "verify_total_seconds": round(elapsed, 3),
    }

    section("Observed values")
    print(json.dumps(OBSERVED, ensure_ascii=False, indent=2, default=str))

    report_path = ROOT / "verify_report.json"
    try:
        report_path.write_text(
            json.dumps(
                {"ok": not FAILURES, "observations": OBSERVED, "failures": FAILURES},
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"  (could not write {report_path}: {exc})")

    section("Result")
    print(
        f"checks recorded: {CHECKS_RUN}; failures: {len(FAILURES)}; "
        f"segmentation plans: {PLANS_RUN}; cuts swept: {CUTS_SWEPT}; "
        f"elapsed {elapsed:.2f}s; report: {report_path}"
    )
    if FAILURES:
        print("\nVERIFY FAILED:")
        for label, detail in FAILURES:
            print(f"  - {label}: {detail[:500]}")
        return 1
    print(
        "VERIFY OK: the length-framed streaming parser reproduces P21 K names and "
        "offsets across the reference matrix, every prefix cut, all segmentations "
        "and boundary cases; results publish before stream end."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
