#!/usr/bin/env python3
"""Local verification entry for the P15 timezone-replay task.

Invocation (fixed by the task):

    /usr/local/bin/python3 verify.py

It drives the project implementation (``replay.py``) and checks it against
the published reference material ``P15.py`` -- both imported as the oracle
generator and executed as a real CLI subprocess.

Coverage
--------
* Headline replay: ``P15.py 109 17`` -> 109 ZONE segments, 545 results;
  every result matches ``["utc-minute", <standard UTC minute>, <sample>]``
  item by item in order, and the wire end offsets match P15's event table.
* Equivalence under whole-read, byte-at-a-time, fixed-block, line and
  deterministic random chunking, across many seeds (the decoder is
  seed-agnostic: it derives timestamps solely from the wire).
* Migration at every byte cut of the small reference wire, at every line
  boundary plus random cuts of the 109-segment wire, and repeated
  checkpoint/restore chains; every recovery blob is <= 128 bytes per route
  and the full 545 results come out exactly once.
* Immediate visibility: per-block returned events equal exactly the
  annotation lines completed inside that block.
* Midnight boundary cases, including two ``AT 0`` siblings in the same
  minute (must not be advanced twice) and double midnight crossings.
* Multi-route ``ChannelBank`` replay of the same 109 segments split over
  four routes, each with its own <=128-byte recovery state.
* The two historical failure modes are reproduced by naive decoders to
  quantify the one-day discrepancy the implementation must avoid.

Exit code is 0 only when every check passes; otherwise 1.
"""

from __future__ import annotations

import importlib.util
import json
import random
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import replay  # noqa: E402
from replay import RECOVERY_LIMIT, ChannelBank, ReplayDecoder, ReplayError  # noqa: E402

P15_PATH = ROOT / "P15.py"

HEADLINE_RECORDS = 109
HEADLINE_SEED = 17
HEADLINE_RESULTS = 5 * HEADLINE_RECORDS  # 545


# ---------------------------------------------------------------------------
# Reference loading / execution
# ---------------------------------------------------------------------------

def load_p15():
    spec = importlib.util.spec_from_file_location("p15_reference", P15_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # the __main__ guard keeps CLI silent
    return module


P15 = load_p15()


def run_p15_cli(records: int, seed: int) -> Dict[str, Any]:
    """Run the published reference exactly as the task's interpreter does."""
    proc = subprocess.run(
        [sys.executable, str(P15_PATH), str(records), str(seed)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"P15.py {records} {seed} failed rc={proc.returncode}\n"
            f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}"
        )
    return json.loads(proc.stdout)


def oracle_from_cli(payload: Dict[str, Any]) -> Tuple[bytes, List[List], List[int]]:
    import base64

    wire = base64.b64decode(payload["wire_base64"])
    outer = payload["events"]  # [[end_offset, ["utc-minute", minute, sample]], ...]
    offsets = [int(item[0]) for item in outer]
    events = [list(item[1]) for item in outer]
    return wire, events, offsets


# ---------------------------------------------------------------------------
# Chunk strategies
# ---------------------------------------------------------------------------

def chunks_whole(wire: bytes) -> List[bytes]:
    return [wire]


def chunks_bytewise(wire: bytes) -> List[bytes]:
    return [wire[i:i + 1] for i in range(len(wire))]


def chunks_fixed(wire: bytes, size: int) -> List[bytes]:
    return [wire[i:i + size] for i in range(0, len(wire), size)]


def chunks_lines(wire: bytes) -> List[bytes]:
    return [line for line in wire.splitlines(keepends=True)]


def chunks_random(wire: bytes, seed: int, lo: int = 1, hi: int = 2048) -> List[bytes]:
    rng = random.Random(seed)
    out: List[bytes] = []
    pos = 0
    while pos < len(wire):
        size = rng.randint(lo, hi)
        out.append(wire[pos:pos + size])
        pos += size
    return out


def drive(wire: bytes, chunks: Sequence[bytes], capture_calls: bool = False):
    dec = ReplayDecoder()
    all_events: List[List] = []
    calls: List[List[List]] = []
    for chunk in chunks:
        produced = dec.feed(chunk)
        all_events.extend(produced)
        if capture_calls:
            calls.append(produced)
    return dec, all_events, calls


def split_segments(wire: bytes) -> List[bytes]:
    blocks: List[bytes] = []
    current = bytearray()
    for line in wire.splitlines(keepends=True):
        if line.startswith(b"ZONE ") and current:
            blocks.append(bytes(current))
            current = bytearray()
        current.extend(line)
    if current:
        blocks.append(bytes(current))
    return blocks


def at_line_end_offsets(wire: bytes) -> List[int]:
    ends: List[int] = []
    pos = 0
    for line in wire.splitlines(keepends=True):
        pos += len(line)
        if line.startswith(b"AT "):
            ends.append(pos)
    return ends


# ---------------------------------------------------------------------------
# Naive buggy decoders (used only to reproduce / quantify the original bug)
# ---------------------------------------------------------------------------

class NaiveNoRollover:
    """Chunk-safe line splitter that never advances the local day.

    Models chunk-recovery losing the midnight-crossing state: every AT is
    stamped with the ZONE's declared day.
    """

    def __init__(self) -> None:
        self._buf = b""
        self._day = 0
        self._off = 0

    def feed(self, chunk: bytes) -> List[List]:
        self._buf += chunk
        out: List[List] = []
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            text = line.decode("utf-8").split(maxsplit=2)
            if text[0] == "ZONE":
                self._day = int(text[1])
                self._off = int(text[2])
            else:
                minute = int(text[1])
                sample = text[2]
                out.append(["utc-minute", self._day * 1440 + minute - self._off, sample])
        return out


class NaivePerZeroAdvance:
    """Advances the day on *every* ``AT 0`` line (per-line special case).

    Models the sibling annotation at the same midnight minute being dragged
    into the next day.
    """

    def __init__(self) -> None:
        self._buf = b""
        self._day = 0
        self._off = 0

    def feed(self, chunk: bytes) -> List[List]:
        self._buf += chunk
        out: List[List] = []
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            text = line.decode("utf-8").split(maxsplit=2)
            if text[0] == "ZONE":
                self._day = int(text[1])
                self._off = int(text[2])
            else:
                minute = int(text[1])
                sample = text[2]
                if minute == 0:
                    self._day += 1
                out.append(["utc-minute", self._day * 1440 + minute - self._off, sample])
        return out


# ---------------------------------------------------------------------------
# Verification report
# ---------------------------------------------------------------------------

class Report:
    def __init__(self) -> None:
        self.failures: List[str] = []
        self.observations: Dict[str, Any] = {}
        self.check_count = 0

    def log(self, message: str = "") -> None:
        print(message, flush=True)

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.check_count += 1
        if ok:
            self.log(f"  [PASS] {name}" + (f" -- {detail}" if detail else ""))
            return True
        self.failures.append(f"{name}: {detail}")
        self.log(f"  [FAIL] {name} -- {detail}")
        return False

    def observe(self, key: str, value: Any) -> None:
        self.observations[key] = value


# ---------------------------------------------------------------------------
# Test stages
# ---------------------------------------------------------------------------

def stage_headline(report: Report) -> Tuple[bytes, List[List], List[int]]:
    report.log("")
    report.log("== 1. Headline reference replay: P15.py 109 17 (109 segments / 545 results) ==")
    payload = run_p15_cli(HEADLINE_RECORDS, HEADLINE_SEED)
    wire, events, offsets = oracle_from_cli(payload)

    inproc = P15.clock_epochs(random.Random(HEADLINE_SEED), HEADLINE_RECORDS)
    inproc_wire = bytes(inproc.data)
    inproc_events = [list(e[1]) for e in inproc.events]

    zone_count = wire.count(b"ZONE ")
    at_count = wire.count(b"\nAT ") + (1 if wire.startswith(b"AT ") else 0)
    sha = hashlib_sha(events)

    report.observe("headline.seed", HEADLINE_SEED)
    report.observe("headline.records", HEADLINE_RECORDS)
    report.observe("headline.wire_bytes", len(wire))
    report.observe("headline.segments", zone_count)
    report.observe("headline.at_lines", at_count)
    report.observe("headline.results", len(events))
    report.observe("headline.events_sha256_16", sha[:16])
    report.observe("headline.max_reference_offset", max(offsets))

    report.check("P15 CLI yields 109 ZONE segments", zone_count == 109, f"zones={zone_count}")
    report.check("P15 CLI yields 545 AT results", len(events) == HEADLINE_RESULTS,
                 f"results={len(events)} at_lines={at_count}")
    report.check("CLI wire matches in-process clock_epochs(17,109)",
                 wire == inproc_wire, f"cli={len(wire)} inproc={len(inproc_wire)}")
    report.check("CLI events match in-process events", events == inproc_events)
    report.check("event shape is [utc-minute, int, sample]",
                 all(isinstance(e, list) and len(e) == 3 and e[0] == "utc-minute"
                     and isinstance(e[1], int) and isinstance(e[2], str) for e in events))
    report.check("reference offsets are exactly AT line end offsets",
                 offsets == at_line_end_offsets(wire),
                 f"offset_entries={len(offsets)}")

    # Real runs of the default and single-record invocations too.
    default_payload = run_p15_cli(4, 17)
    _, default_events, _ = oracle_from_cli(default_payload)
    one_payload = run_p15_cli(1, 17)
    _, one_events, _ = oracle_from_cli(one_payload)
    report.check("P15 default invocation (4 records) gives 20 results",
                 len(default_events) == 20, f"got={len(default_events)}")
    report.check("P15 single-record invocation gives 5 results",
                 len(one_events) == 5, f"got={len(one_events)}")

    report.log(f"  observation: wire={len(wire)}B segments={zone_count} "
               f"results={len(events)} sha256={sha[:16]}")
    report.log(f"  first segment anchors: {events[:5]}")
    return wire, events, offsets


def hashlib_sha(events: List[List]) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(events, ensure_ascii=False).encode("utf-8")).hexdigest()


def stage_chunk_equivalence(report: Report, wire: bytes, oracle: List[List]) -> None:
    report.log("")
    report.log("== 2. Chunking equivalence (same input, every cut strategy) ==")
    strategies: List[Tuple[str, List[bytes]]] = [
        ("whole-block", chunks_whole(wire)),
        ("byte-at-a-time", chunks_bytewise(wire)),
        ("line-at-a-time", chunks_lines(wire)),
    ]
    for size in (1, 2, 3, 7, 37, 64, 128, 129, 256, 512, 1024, 4096):
        strategies.append((f"fixed-block-{size}", chunks_fixed(wire, size)))
    for seed in range(12):
        strategies.append((f"random-cuts-{seed}", chunks_random(wire, 1000 + seed)))
    for seed in range(4):
        strategies.append((f"tiny-random-{seed}", chunks_random(wire, 4000 + seed, 1, 5)))

    passed = 0
    first_error: Optional[str] = None
    max_events_seen = 0
    for name, chunks in strategies:
        dec, got, _ = drive(wire, chunks)
        max_events_seen = max(max_events_seen, len(got))
        if got == oracle and dec.segments == 109 and dec.emitted == 545:
            passed += 1
        elif first_error is None:
            first_error = f"{name}: got {len(got)} events; first diff=" + str(
                next(((i, g, o) for i, (g, o) in enumerate(zip(got, oracle)) if g != o),
                     "length"))
    report.observe("chunk_strategies_total", len(strategies))
    report.observe("chunk_strategies_passed", passed)
    report.check("all headline chunk strategies reproduce the 545 standard events",
                 passed == len(strategies),
                 f"{passed}/{len(strategies)} passed" + (f"; first={first_error}" if first_error else ""))

    # Seed-independence: other canonical 109-segment replays.
    seed_results: Dict[int, int] = {}
    seed_ok = True
    seed_detail = []
    for seed in (0, 78769, 42, 20261212, 31337):
        p = P15.clock_epochs(random.Random(seed), HEADLINE_RECORDS)
        w = bytes(p.data)
        expected = [list(e[1]) for e in p.events]
        for name, chunks in (
            ("whole", chunks_whole(w)),
            ("fixed-37", chunks_fixed(w, 37)),
            ("fixed-128", chunks_fixed(w, 128)),
            ("random", chunks_random(w, seed)),
            ("byte", chunks_bytewise(w)),
        ):
            _, got, _ = drive(w, chunks)
            if got != expected:
                seed_ok = False
                seed_detail.append(f"seed={seed} strategy={name} len={len(got)}/{len(expected)}")
        seed_results[seed] = len(expected)
    report.observe("multi_seed_109_results", seed_results)
    report.check("decoder matches P15 for 5 additional 109-segment seeds x 5 chunkings",
                 seed_ok, "; ".join(seed_detail[:3]) if seed_detail else "25/25 runs exact")

    # Smaller record counts as boundary coverage.
    count_ok = True
    count_detail = []
    for n in (1, 2, 3, 4, 5, 13):
        for seed in (17, 1, 99):
            p = P15.clock_epochs(random.Random(seed), n)
            w = bytes(p.data)
            expected = [list(e[1]) for e in p.events]
            _, got, _ = drive(w, chunks_random(w, seed * 13 + n, 1, 97))
            if got != expected:
                count_ok = False
                count_detail.append(f"n={n} seed={seed}")
    report.check("record counts 1..13 across seeds match reference",
                 count_ok, "; ".join(count_detail[:3]) if count_detail else "18/18 runs exact")


def stage_visibility(report: Report, wire: bytes, oracle: List[List]) -> None:
    report.log("")
    report.log("== 3. Immediate visibility: complete line returned in its own block ==")
    at_ends = at_line_end_offsets(wire)
    total_calls_checked = 0
    calls_with_events = 0
    ok = True
    detail = ""
    for name, chunks in (
        ("bytewise", chunks_bytewise(wire)),
        ("fixed-37", chunks_fixed(wire, 37)),
        ("fixed-128", chunks_fixed(wire, 128)),
        ("random-a", chunks_random(wire, 7)),
        ("random-b", chunks_random(wire, 77, 1, 64)),
    ):
        dec = ReplayDecoder()
        prev_end = 0
        cumulative = 0
        for chunk in chunks:
            cumulative += len(chunk)
            produced = dec.feed(chunk)
            total_calls_checked += 1
            newly = [i for i, end in enumerate(at_ends) if prev_end < end <= cumulative]
            expected_call = [oracle[i] for i in newly]
            if produced != expected_call:
                ok = False
                detail = (f"{name} call-end={cumulative}: produced={produced} "
                          f"expected={expected_call}")
                break
            if produced:
                calls_with_events += 1
            prev_end = cumulative
        if not ok:
            break
    report.observe("visibility_calls_checked", total_calls_checked)
    report.observe("visibility_calls_with_results", calls_with_events)
    report.check("each feed returns exactly the lines completed by that block",
                 ok, detail or f"{total_calls_checked} block calls aligned")

    # Explicit split: two complete AT lines plus a half line in one block;
    # the half line becomes visible exactly in the block carrying its LF.
    probe = b"ZONE 100 0\nAT 1436 alpha\nAT 1439 alpha\nAT 0 alpha"
    dec = ReplayDecoder()
    first = dec.feed(probe)
    completes_midnight = dec.feed(b"\n")  # terminates the pending AT 0 line
    next_line = dec.feed(b"AT 8 alpha\n")
    expected_first = [["utc-minute", 100 * 1440 + 1436, "alpha"],
                      ["utc-minute", 100 * 1440 + 1439, "alpha"]]
    expected_midnight = [["utc-minute", 101 * 1440 + 0, "alpha"]]
    expected_next = [["utc-minute", 101 * 1440 + 8, "alpha"]]
    report.check(
        "complete lines emit immediately; trailing half emits at its terminating block",
        first == expected_first
        and completes_midnight == expected_midnight
        and next_line == expected_next,
        f"first={first} midnight_block={completes_midnight} next_block={next_line}",
    )


def stage_migration(report: Report, wire: bytes, oracle: List[List],
                    small_wire: bytes, small_oracle: List[List]) -> None:
    report.log("")
    report.log("== 4. Migration at arbitrary cuts, 128-byte recovery budget, no resend ==")

    # 4a. Every byte cut on the small (default 4-record) reference wire.
    cuts_ok = 0
    small_max_ckpt = 0
    first_err: Optional[str] = None
    for k in range(len(small_wire) + 1):
        a = ReplayDecoder()
        ea = a.feed(small_wire[:k])
        ck = a.checkpoint()
        small_max_ckpt = max(small_max_ckpt, len(ck))
        b = ReplayDecoder.restore(ck)
        eb = b.feed(small_wire[k:])
        if ea + eb == small_oracle and len(ck) <= RECOVERY_LIMIT:
            cuts_ok += 1
        elif first_err is None:
            first_err = f"small cut k={k}"
    report.observe("migration.small_every_byte_cuts", len(small_wire) + 1)
    report.observe("migration.small_cuts_passed", cuts_ok)
    report.observe("migration.small_max_checkpoint_bytes", small_max_ckpt)
    report.check("every byte cut of P15 default wire migrates exactly",
                 cuts_ok == len(small_wire) + 1 and small_max_ckpt <= RECOVERY_LIMIT,
                 f"{cuts_ok}/{len(small_wire) + 1} cuts, max_ckpt={small_max_ckpt}B"
                 + (f" err={first_err}" if first_err else ""))

    # 4b. Canonical wire: every line-end cut plus deterministic random cuts.
    line_end_cuts = [i + 1 for i, byte in enumerate(wire) if byte == 0x0A]
    rng = random.Random(20261212)
    random_cuts = sorted(rng.sample(range(1, len(wire)), 240))
    cuts = sorted(set([0, len(wire)] + line_end_cuts + random_cuts))
    canon_ok = 0
    canon_max_ckpt = 0
    canon_first_err: Optional[str] = None
    duplicate_keys = 0
    for k in cuts:
        a = ReplayDecoder()
        ea = a.feed(wire[:k])
        ck = a.checkpoint()
        canon_max_ckpt = max(canon_max_ckpt, len(ck))
        if len(ck) > RECOVERY_LIMIT:
            canon_first_err = f"checkpoint {len(ck)}B > 128 at cut {k}"
            break
        b = ReplayDecoder.restore(ck)
        eb = b.feed(wire[k:])
        merged = ea + eb
        if merged == oracle:
            canon_ok += 1
        elif canon_first_err is None:
            canon_first_err = f"canonical cut k={k}: len={len(merged)}/{len(oracle)}"
    report.observe("migration.canonical_cuts", len(cuts))
    report.observe("migration.canonical_cuts_passed", canon_ok)
    report.observe("migration.canonical_max_checkpoint_bytes", canon_max_ckpt)
    report.check("canonical line-boundary + random cuts migrate with exact 545 results",
                 canon_ok == len(cuts) and canon_max_ckpt <= RECOVERY_LIMIT,
                 f"{canon_ok}/{len(cuts)} cuts, max_ckpt={canon_max_ckpt}B"
                 + (f" err={canon_first_err}" if canon_first_err else ""))

    # 4c. Every-byte checkpoint-size sweep using one bytewise-fed route.
    sweep = ReplayDecoder()
    sweep_max = 0
    sweep_ok = True
    for i in range(len(wire)):
        sweep.feed(wire[i:i + 1])
        size = sweep.checkpoint_size()
        sweep_max = max(sweep_max, size)
        if size > RECOVERY_LIMIT:
            sweep_ok = False
            break
    report.observe("migration.bytewise_sweep_positions", len(wire))
    report.observe("migration.bytewise_max_checkpoint_bytes", sweep_max)
    report.check("checkpoint stays within 128B at every one of 9764 byte positions",
                 sweep_ok and sweep_max <= RECOVERY_LIMIT,
                 f"positions={len(wire)} max={sweep_max}B limit={RECOVERY_LIMIT}")

    # 4d. Repeated migration after every chunk of a random block delivery.
    chunks = chunks_random(wire, 555, 1, 1500)
    dec = ReplayDecoder()
    collected: List[List] = []
    chain_max = 0
    migrations = 0
    for chunk in chunks:
        collected.extend(dec.feed(chunk))
        ck = dec.checkpoint()
        chain_max = max(chain_max, len(ck))
        dec = ReplayDecoder.restore(ck)  # migration to a fresh route instance
        migrations += 1
    keys = [(e[2], e[1]) for e in collected]
    duplicate_keys = len(keys) - len(set(keys))
    report.observe("migration.repeated_blocks", len(chunks))
    report.observe("migration.repeated_migrations", migrations)
    report.observe("migration.chain_max_checkpoint_bytes", chain_max)
    report.observe("migration.duplicate_sample_minute_pairs", duplicate_keys)
    report.check("repeated checkpoint/restore chain yields 545 unique results",
                 collected == oracle and dec.emitted == HEADLINE_RESULTS
                 and duplicate_keys == 0 and chain_max <= RECOVERY_LIMIT,
                 f"chunks={len(chunks)} migrations={migrations} "
                 f"events={len(collected)} watermark={dec.emitted} max_ckpt={chain_max}B "
                 f"dupes={duplicate_keys}")

    # 4e. Checkpoint determinism / corruption rejection.
    d = ReplayDecoder()
    d.feed(wire[:1234])
    ck1 = d.checkpoint()
    ck2 = d.checkpoint()
    tamper_ok = False
    try:
        ReplayDecoder.restore(b"not-a-checkpoint-blob")
    except ReplayError:
        tamper_ok = True
    report.check("checkpoint encoding is deterministic and rejects bad blobs",
                 ck1 == ck2 and tamper_ok, f"ckpt={len(ck1)}B")


def stage_edge_cases(report: Report) -> None:
    report.log("")
    report.log("== 5. Midnight / boundary edge cases ==")
    cases: List[Tuple[str, bytes, List[List]]] = [
        (
            "midnight-same-minute-siblings-offset+345",
            b"ZONE 100 345\n"
            b"AT 1439 s0\n"
            b"AT 0 s1\n"
            b"AT 0 s2\n"
            b"AT 8 s3\n"
            b"AT 22 s4\n",
            [["utc-minute", 145094, "s0"],
             ["utc-minute", 145095, "s1"],
             ["utc-minute", 145095, "s2"],
             ["utc-minute", 145103, "s3"],
             ["utc-minute", 145117, "s4"]],
        ),
        (
            "midnight-negative-offset-420",
            b"ZONE 100 -420\nAT 1436 a\nAT 1439 b\nAT 0 c\n",
            [["utc-minute", 145856, "a"],
             ["utc-minute", 145859, "b"],
             ["utc-minute", 145860, "c"]],
        ),
        (
            "midnight-zero-offset",
            b"ZONE 5 0\nAT 1439 a\nAT 0 b\n",
            [["utc-minute", 8639, "a"], ["utc-minute", 8640, "b"]],
        ),
        (
            "double-crossing-with-repeated-midnight",
            b"ZONE 10 0\n"
            b"AT 1439 a\nAT 0 b\nAT 0 c\n"
            b"AT 1439 d\nAT 0 e\nAT 0 f\n",
            [["utc-minute", 15839, "a"],
             ["utc-minute", 15840, "b"],
             ["utc-minute", 15840, "c"],
             ["utc-minute", 17279, "d"],
             ["utc-minute", 17280, "e"],
             ["utc-minute", 17280, "f"]],
        ),
        (
            "crlf-and-utf8-sample",
            "ZONE 7 60\r\nAT 0 café\r\n".encode("utf-8"),
            [["utc-minute", 7 * 1440 + 0 - 60, "café"]],
        ),
    ]

    all_ok = True
    max_edge_ckpt = 0
    for name, wire, expected in cases:
        whole = ReplayDecoder().feed(wire)
        _, byte_got, _ = drive(wire, chunks_bytewise(wire))
        # Every-byte migration for the small edge wires.
        mig_ok = True
        for k in range(len(wire) + 1):
            a = ReplayDecoder()
            ea = a.feed(wire[:k])
            ck = a.checkpoint()
            max_edge_ckpt = max(max_edge_ckpt, len(ck))
            b = ReplayDecoder.restore(ck)
            eb = b.feed(wire[k:])
            if ea + eb != expected or len(ck) > RECOVERY_LIMIT:
                mig_ok = False
                break
        ok = whole == expected and byte_got == expected and mig_ok
        all_ok = all_ok and ok
        report.check(f"edge: {name}", ok,
                     f"whole={whole} bytewise={byte_got} every-cut-migration={mig_ok}")
    report.observe("edge_cases", len(cases))
    report.observe("edge_max_checkpoint_bytes", max_edge_ckpt)
    report.check("all midnight edge cases pass whole/bytewise/every-cut migration", all_ok)

    # Protocol validation.
    err_cases = [b"AT 1000 lonely\n", b"ZONE x 0\n", b"BOGUS 1\n"]
    raised = 0
    for bad in err_cases:
        try:
            ReplayDecoder().feed(bad)
        except ReplayError:
            raised += 1
    report.check("malformed / out-of-order lines raise ReplayError", raised == len(err_cases),
                 f"{raised}/{len(err_cases)} rejected")


# ---------------------------------------------------------------------------
# Randomized differential fuzz against an independent whole-buffer oracle
# ---------------------------------------------------------------------------

def fuzz_oracle(wire: bytes) -> List[List]:
    """Independent reference implementing the edge-triggered crossing rule."""
    out: List[List] = []
    day: Optional[int] = None
    offset = 0
    prev_z: Optional[int] = None
    for raw in wire.split(b"\n"):
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        if not raw.strip():
            continue
        fields = raw.decode("utf-8").split(maxsplit=2)
        if fields[0] == "ZONE":
            day = int(fields[1])
            offset = int(fields[2])
            prev_z = None
        else:
            z = int(fields[1])
            sample = fields[2]
            if prev_z is not None and z < prev_z:
                day = day + 1  # type: ignore[operator]
            out.append(["utc-minute", day * 1440 + z - offset, sample])  # type: ignore[operator]
            prev_z = z
    return out


def fuzz_wire(rng: random.Random) -> bytes:
    parts: List[bytes] = []
    for _ in range(rng.randint(1, 6)):
        day = rng.randint(0, 5000)
        offset = rng.choice([-420, -300, -120, 0, 60, 345, 599])
        parts.append(f"ZONE {day} {offset}\n".encode("utf-8"))
        z = rng.choice([0, 1, 7, 30, 120, 720, 1436, 1439])
        for j in range(rng.randint(1, 12)):
            if rng.random() < 0.35:
                z = rng.choice([0, 0, 1, 2, 8, rng.randint(0, 30)])
            else:
                z = max(0, min(1439, z + rng.randint(-5, 200)))
            token = f"t-{j}-{rng.randint(0, 9999)}"
            parts.append(f"AT {z} {token}\n".encode("utf-8"))
    return b"".join(parts)


def stage_fuzz(report: Report) -> None:
    report.log("")
    report.log("== 5b. Randomized differential fuzz (diverse midnight walks) ==")
    rng = random.Random(78769)
    trials = 160
    checks = 0
    failures = 0
    max_ckpt = 0
    first_error = ""

    def one_trial(trial: int) -> Optional[str]:
        nonlocal checks, max_ckpt
        wire = fuzz_wire(rng)
        expected = fuzz_oracle(wire)
        checks += 1
        if ReplayDecoder().feed(wire) != expected:
            return f"trial {trial}: whole-feed mismatch"
        chunks: List[bytes] = []
        pos = 0
        while pos < len(wire):
            size = rng.randint(1, 48)
            chunks.append(wire[pos:pos + size])
            pos += size
        dec = ReplayDecoder()
        merged: List[List] = []
        for chunk in chunks:
            merged.extend(dec.feed(chunk))
            ck = dec.checkpoint()
            max_ckpt = max(max_ckpt, len(ck))
            if len(ck) > RECOVERY_LIMIT:
                return f"trial {trial}: checkpoint {len(ck)}B > 128"
            dec = ReplayDecoder.restore(ck)
        checks += 1
        if merged != expected or dec.emitted != len(expected):
            return f"trial {trial}: chunk/migration mismatch " \
                   f"({len(merged)} vs {len(expected)})"
        if len(wire) <= 260:  # exhaustive every-byte migration on small wires
            for cut in range(len(wire) + 1):
                a = ReplayDecoder()
                ea = a.feed(wire[:cut])
                ck = a.checkpoint()
                b = ReplayDecoder.restore(ck)
                eb = b.feed(wire[cut:])
                checks += 1
                if ea + eb != expected or len(ck) > RECOVERY_LIMIT:
                    return f"trial {trial}: cut k={cut} mismatch"
        return None

    for trial in range(trials):
        error = one_trial(trial)
        if error is not None:
            failures += 1
            first_error = error
            break

    report.observe("fuzz.trials", trials)
    report.observe("fuzz.checks", checks)
    report.observe("fuzz.failures", failures)
    report.observe("fuzz.max_checkpoint_bytes", max_ckpt)
    report.check("160 randomized wires x chunk/migration/every-cut differential checks pass",
                 failures == 0,
                 f"trials={trials} checks={checks} max_ckpt={max_ckpt}B"
                 + (f" first_error={first_error}" if first_error else ""))


def stage_channels(report: Report, wire: bytes, oracle: List[List]) -> None:
    report.log("")
    report.log("== 6. Multi-route replay: same 109 segments split over 4 channels ==")
    segments = split_segments(wire)
    assert len(segments) == 109, f"expected 109 segment blocks, got {len(segments)}"
    bounds = [0, 28, 55, 82, 109]  # 28 + 27 + 27 + 27 = 109
    bank = ChannelBank()
    total_events = 0
    total_segments = 0
    channel_max_sizes: Dict[str, int] = {}
    all_channel_ok = True
    details = []
    for c, (lo, hi) in enumerate(zip(bounds, bounds[1:])):
        name = f"route-{c}"
        channel_wire = b"".join(segments[lo:hi])
        expected = oracle[5 * lo:5 * hi]
        chunks = chunks_random(channel_wire, 700 + c, 1, 400)
        dec = bank.channel(name)
        got: List[List] = []
        max_size = 0
        for chunk in chunks:
            got.extend(dec.feed(chunk))
            ck = dec.checkpoint()
            max_size = max(max_size, len(ck))
            bank.restore(name, ck)  # migrate this route to a fresh recovery instance
            dec = bank.channel(name)
        ok = got == expected and max_size <= RECOVERY_LIMIT and dec.segments == hi - lo
        all_channel_ok = all_channel_ok and ok
        channel_max_sizes[name] = max_size
        total_events += len(got)
        total_segments += dec.segments
        details.append(f"{name}: seg={hi-lo} events={len(got)} max_ckpt={max_size}B ok={ok}")
    bank.assert_within_budget()
    report.observe("channels.count", len(bounds) - 1)
    report.observe("channels.total_segments", total_segments)
    report.observe("channels.total_results", total_events)
    report.observe("channels.max_checkpoint_bytes", channel_max_sizes)
    for detail in details:
        report.log(f"    {detail}")
    report.check("four routes collectively replay 109 segments / 545 results exactly",
                 all_channel_ok and total_segments == 109 and total_events == 545,
                 f"segments={total_segments} results={total_events}")
    report.check("every route recovery blob <= 128 bytes",
                 all(v <= RECOVERY_LIMIT for v in channel_max_sizes.values()),
                 json.dumps(channel_max_sizes))


def stage_bug_demonstration(report: Report, wire: bytes, oracle: List[List]) -> None:
    report.log("")
    report.log("== 7. Historical failure modes reproduced on real reference data ==")
    naive = NaiveNoRollover()
    got: List[List] = []
    for chunk in chunks_random(wire, 31337, 1, 512):
        got.extend(naive.feed(chunk))
    mismatches = [(i, g, o) for i, (g, o) in enumerate(zip(got, oracle)) if g != o]
    deltas = sorted({g[1] - o[1] for _, g, o in mismatches})
    report.observe("bugdemo.naive_no_rollover_mismatches", len(mismatches))
    report.observe("bugdemo.naive_no_rollover_minute_deltas", deltas)
    report.check("naive lost-rollover decoder is exactly one day (-1440m) wrong on "
                 "3 per segment x 109 = 327 post-midnight results",
                 len(mismatches) == 327 and deltas == [-1440],
                 f"mismatches={len(mismatches)} deltas={deltas}")

    sibling_wire = (b"ZONE 100 345\nAT 1439 s0\nAT 0 s1\nAT 0 s2\nAT 8 s3\n")
    buggy = NaivePerZeroAdvance()
    buggy_out: List[List] = []
    for chunk in chunks_bytewise(sibling_wire):
        buggy_out.extend(buggy.feed(chunk))
    correct_s2 = ["utc-minute", 145095, "s2"]
    wrong_s2 = buggy_out[2]
    report.observe("bugdemo.per_zero_sibling_correct", correct_s2)
    report.observe("bugdemo.per_zero_sibling_observed", wrong_s2)
    report.check("per-line z==0 rule drags the same-minute sibling one day forward "
                 "(the documented secondary bug)",
                 wrong_s2 == ["utc-minute", 146535, "s2"] and wrong_s2 != correct_s2,
                 f"observed s2={wrong_s2} correct={correct_s2}")

    # Codec compatibility with the varint helper shipped in P15.py.
    codec_ok = True
    codec_bad: Optional[int] = None
    for value in (0, 1, 2, 127, 128, 129, 16383, 16384, 2097151, 2097152, 545, 9764, 10**9):
        if replay.varint_encode(value) != P15.vint(value):
            codec_ok = False
            codec_bad = value
            break
    report.check("checkpoint varint framing is byte-identical to P15.vint",
                 codec_ok, f"first divergence at {codec_bad}" if codec_bad is not None else "")


def stage_api_surface(report: Report) -> None:
    report.log("")
    report.log("== 8. Public API smoke ==")
    wire = b"ZONE 1 0\nAT 0 hello\n"
    via_function = replay.replay_wire(wire)
    via_chunks = replay.replay_wire(b"", chunks=[b"ZONE 1 0\n", b"AT 0 hel", b"lo\n"])
    expected = [["utc-minute", 1 * 1440 + 0 - 0, "hello"]]
    report.check("replay_wire whole and chunked convenience API",
                 via_function == expected and via_chunks == expected,
                 f"whole={via_function} chunked={via_chunks}")
    dec = ReplayDecoder()
    dec.feed(wire)
    ck = dec.checkpoint()
    restored = ReplayDecoder.restore(ck)
    report.check("checkpoint/restore round-trip type and budget",
                 isinstance(ck, bytes) and len(ck) <= RECOVERY_LIMIT
                 and restored.emitted == 1 and restored.segments == 1,
                 f"ckpt={len(ck)}B")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    report = Report()
    report.log("P15 timezone-replay -- local verification")
    report.log(f"interpreter: {sys.executable}")
    report.log(f"workspace:   {ROOT}")
    report.log(f"reference:   {P15_PATH} (preserved, unmodified)")
    report.log(f"implementation: {ROOT / 'replay.py'}")

    try:
        wire, oracle, _offsets = stage_headline(report)

        # Small reference wire used for exhaustive every-cut migration.
        small_payload = run_p15_cli(4, HEADLINE_SEED)
        small_wire, small_oracle, _ = oracle_from_cli(small_payload)

        stage_chunk_equivalence(report, wire, oracle)
        stage_visibility(report, wire, oracle)
        stage_migration(report, wire, oracle, small_wire, small_oracle)
        stage_edge_cases(report)
        stage_fuzz(report)
        stage_channels(report, wire, oracle)
        stage_bug_demonstration(report, wire, oracle)
        stage_api_surface(report)
    except Exception as exc:  # noqa: BLE001 - any harness failure is nonzero
        import traceback

        report.log("")
        report.log("[FATAL] verification harness raised an unexpected exception:")
        traceback.print_exc()
        report.failures.append(f"harness exception: {exc!r}")

    report.log("")
    report.log("------------------------------------------------------------")
    report.log(f"checks executed: {report.check_count}; failures: {len(report.failures)}")
    report.log("OBSERVATIONS " + json.dumps(report.observations, ensure_ascii=False,
                                            sort_keys=True))
    if report.failures:
        report.log("VERIFY FAILED:")
        for failure in report.failures:
            report.log(f"  - {failure}")
        return 1
    report.log(f"VERIFY PASSED: 109 segments / 545 results exact; "
               f"all chunk, migration, visibility, edge and 128B-budget checks OK "
               f"({report.check_count} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
