#!/usr/local/bin/python3
"""Local verification entry for the two-lane credit multiplexer.

Run with::

    /usr/local/bin/python3 verify.py

It rebuilds the published P25 reference material, replays its wire streams
through this project's implementation (whole and fragmented), and checks the
exact invariants from the task:

* 109-round / two-lane replay yields exactly 436 emittable tokens;
* lane number, token value and emission order match the reference byte-for-byte
  (including absolute wire offsets);
* a token is emitted in the very block that makes it emittable;
* a credit-starved lane never blocks the other lane;
* switching readers mid credit-row neither loses nor duplicates a token;
* a handoff snapshot, un-emitted tokens included, is at most 192 bytes and the
  retired (old) connection cannot take part in recovery.

Exits non-zero if any check fails.
"""

import importlib.util
import os
import random
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from credit_mux import (  # noqa: E402
    CreditMux, OldConnectionError, CarryOverflow,
    vint, read_vint, zigzag, unzigzag, MAX_CARRY_BYTES,
)


def _load_reference():
    spec = importlib.util.spec_from_file_location(
        "P25_ref", os.path.join(ROOT, "P25.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P25 = _load_reference()

PASS = 0
FAILURES = []
OBSERVATIONS = []


def check(name, condition, detail=""):
    global PASS
    if condition:
        PASS += 1
        print("  ok   %s %s" % (name, detail))
    else:
        FAILURES.append(name)
        print("  FAIL %s %s" % (name, detail))


def observe(label, value):
    OBSERVATIONS.append((label, value))
    print("  -- %s: %s" % (label, value))


def replay_events(wire):
    """Reference-independent oracle: per-lane FIFO on the shared stream."""
    credit = [0, 0]
    queues = [[], []]
    offset = 0
    events = []
    for raw in wire.split(b"\n"):
        if not raw:
            continue
        size = len(raw) + 1
        parts = raw.split()
        lane = int(parts[1])
        if parts[0] == b"D":
            queues[lane].append(int(parts[2]))
        else:
            credit[lane] += int(parts[2])
        while credit[lane] > 0 and queues[lane]:
            credit[lane] -= 1
            events.append([offset + size,
                           ["token", lane, queues[lane].pop(0)]])
        offset += size
    return events


# --------------------------------------------------------------------------- #
def test_reference_replay():
    print("[1] 109-round double-lane replay against the published reference")
    pack = P25.credit_lanes(random.Random(17), 109)
    wire = bytes(pack.data)

    mux = CreditMux()
    emitted = mux.feed(wire)

    check("event count is 436", len(mux.events) == 436,
          "(observed %d)" % len(mux.events))
    check("feed() returns the same events it stores", emitted == mux.events)
    check("exact match of lane/value/order/offset vs reference",
          mux.events == pack.events)
    check("matches independent FIFO oracle",
          replay_events(wire) == pack.events)

    lanes = [ev[1][1] for ev in mux.events]
    check("218 tokens per lane",
          lanes.count(0) == 218 and lanes.count(1) == 218,
          "(lane0=%d lane1=%d)" % (lanes.count(0), lanes.count(1)))

    offsets = [ev[0] for ev in mux.events]
    check("offsets are non-decreasing along the shared stream",
          all(a <= b for a, b in zip(offsets, offsets[1:])))
    # Per-lane emission order must follow the deposit order on the wire.
    for lane in (0, 1):
        deposited = [int(ln.split()[2]) for ln in wire.split(b"\n")
                     if ln.startswith(b"D %d " % lane)]
        emitted_lane = [ev[1][2] for ev in mux.events if ev[1][1] == lane]
        check("lane %d emits in deposit (FIFO) order" % lane,
              emitted_lane == deposited[:len(emitted_lane)])
    check("final offset reaches the whole wire", mux.offset == len(wire),
          "(%d == %d)" % (mux.offset, len(wire)))
    observe("109-round wire bytes", len(wire))
    observe("emittable tokens", len(mux.events))
    observe("first event", mux.events[0])
    observe("last event", mux.events[-1])


def test_many_seeds_and_chunkings():
    print("[2] multi-seed replay, whole stream and random fragmentation")
    rng = random.Random(99)
    for seed in range(25):
        for n in (1, 2, 7, 50):
            pack = P25.credit_lanes(random.Random(seed), n)
            wire = bytes(pack.data)

            whole = CreditMux().feed(wire)
            check("seed=%d n=%d whole-stream match" % (seed, n),
                  whole == pack.events)
            check("seed=%d n=%d oracle match" % (seed, n),
                  replay_events(wire) == pack.events)

            # Feed the exact same wire in random byte-sized fragments.
            mux = CreditMux()
            pos = 0
            while pos < len(wire):
                step = rng.randrange(1, 6)
                mux.feed(wire[pos:pos + step])
                pos += step
            check("seed=%d n=%d fragmented match" % (seed, n),
                  mux.events == pack.events)
    observe("random chunking trials", 25 * 4)


def test_block_immediacy():
    print("[3] a token appears in the block that makes it emittable")
    mux = CreditMux()
    check("credit before any deposit emits nothing",
          mux.feed("C 0 1\n") == [])

    block = mux.feed("D 0 42\n")
    check("deposit against waiting credit emits immediately in that block",
          block == [[13, ["token", 0, 42]]], str(block))

    # A credit record drains every queued token it can pay for, in FIFO order.
    mux = CreditMux()
    mux.feed("D 1 5\nD 1 6\nD 1 7\n")
    check("no credit => nothing emitted", mux.events == [])
    block = mux.feed("C 1 2\n")
    check("credit 2 drains exactly the two oldest queued tokens",
          block == [[24, ["token", 1, 5]], [24, ["token", 1, 6]]], str(block))
    check("the third token stays queued", mux.queues[1] == [7])


def test_starved_lane_does_not_block_ready_lane():
    print("[4] slow, credit-starved lane never blocks the ready lane")
    mux = CreditMux()
    # Lane 1 builds a backlog; lane 0 gets credit and keeps emitting.
    mux.feed("D 1 100\nD 1 101\nD 1 102\n")
    mux.feed("C 0 3\n")
    block = mux.feed("D 0 1\nD 0 2\nD 0 3\n")
    check("lane 0 emits while lane 1 is starved",
          block == [[36, ["token", 0, 1]],
                    [42, ["token", 0, 2]],
                    [48, ["token", 0, 3]]], str(block))
    check("starved lane keeps its full backlog", mux.queues[1] == [100, 101, 102])

    # Late credit recovers the slow lane; its tokens drain in queue order.
    block = mux.feed("C 1 5\n")
    check("slow lane drains in FIFO order when credit recovers",
          block == [[54, ["token", 1, 100]],
                    [54, ["token", 1, 101]],
                    [54, ["token", 1, 102]]], str(block))
    check("unused credit is retained", mux.credit[1] == 2)


def test_mid_row_reader_switch():
    print("[5] reader switch in the middle of a credit row")
    wire = (b"C 1 1\n"        # credit for lane 1, no token yet
            b"D 1 8\n"        # token 8 cannot emit: credit row not yet seen
            b"C 0 1\nD 0 4\n"
            b"D 1 9\nC 0 1\n")
    reference = CreditMux().feed(wire)

    # Cut inside the "C 1 1\n" credit row at the very start of the stream:
    # the credit has not fully arrived, so token 8 must not be emitted early.
    cut = 3                                  # leaves b"1 1\n" for the new conn
    old = CreditMux()
    old.feed(wire[:cut])
    before = list(old.events)
    check("partial credit row emits nothing", old.events == [])
    check("no credit balance before the row completes", old.credit[1] == 0)

    snapshot = old.switch_reader()
    check("handoff fits the 192-byte budget",
          len(snapshot) <= MAX_CARRY_BYTES, "(%d bytes)" % len(snapshot))
    carried = CreditMux.restore(snapshot, wire_offset=old.offset)
    check("snapshot carries the partial credit row bytes",
          bytes(carried._buf) == b"C 1")

    # The old connection is retired and cannot join the recovery.
    refused = False
    try:
        old.feed(wire[cut:])
    except OldConnectionError:
        refused = True
    check("old connection refuses further data", refused)
    refused2 = False
    try:
        old.switch_reader()
    except OldConnectionError:
        refused2 = True
    check("old connection cannot be switched again", refused2)

    new = CreditMux.restore(snapshot, wire_offset=old.offset)
    new.feed(wire[cut:])
    check("recovered stream emits exactly the reference events",
          before + new.events == reference,
          str(before + new.events))
    # The one unit of credit must produce exactly one token (no duplicate).
    lane1 = [ev for ev in new.events if ev[1][1] == 1]
    check("the completed credit row sends token 8 exactly once",
          lane1 == [[12, ["token", 1, 8]]], str(lane1))
    check("token 9 stays queued (only one credit)", new.queues[1] == [9])


def test_random_switch_equivalence():
    print("[6] random reader switches reproduce an unbroken stream")
    rng = random.Random(7)
    max_seen = 0
    for trial in range(40):
        pack = P25.credit_lanes(random.Random(1000 + trial), 12)
        wire = bytes(pack.data)

        whole = CreditMux().feed(wire)

        mux = CreditMux()
        collected = []
        pos = 0
        while pos < len(wire):
            cut = min(len(wire), pos + rng.randrange(1, 40))
            mux.feed(wire[pos:cut])
            pos = cut
            if rng.random() < 0.4 and pos < len(wire):
                collected.extend(mux.events)
                mux.events = []
                snap = mux.switch_reader()
                max_seen = max(max_seen, len(snap))
                assert len(snap) <= MAX_CARRY_BYTES
                offset = mux.offset
                mux = CreditMux.restore(snap, wire_offset=offset)
        collected.extend(mux.events)
        check("trial %d switch chain matches unbroken stream" % trial,
              collected == whole)
    observe("largest handoff snapshot in replay trials (bytes)", max_seen)


def test_carry_budget_and_overflow():
    print("[7] 192-byte carry budget, un-emitted tokens included")
    # Queued tokens are part of the carried data.
    mux = CreditMux()
    mux.feed(b"".join(b"D 0 -99\n" for _ in range(20)))
    snap = mux.switch_reader()
    check("20 queued tokens fit inside the budget",
          len(snap) <= MAX_CARRY_BYTES, "(%d bytes)" % len(snap))

    big = CreditMux()
    big.feed(b"".join(b"D 1 -99\n" for _ in range(100)))
    check("100 queued tokens exceed the budget",
          big.carry_size() > MAX_CARRY_BYTES,
          "(%d bytes)" % big.carry_size())
    overflowed = False
    try:
        big.switch_reader()
    except CarryOverflow:
        overflowed = True
    check("overflow raises CarryOverflow", overflowed)
    check("overflow leaves the connection attached and usable",
          not big._detached)
    block = big.feed("C 1 1\n")
    check("overflowed connection still drains correctly afterwards",
          block == [[806, ["token", 1, -99]]], str(block))

    # Largest snapshot that still fits must be accepted.
    probe = CreditMux()
    count = 0
    while True:
        probe.feed("D 0 -99\n")
        count += 1
        if probe.carry_size() > MAX_CARRY_BYTES:
            count -= 1
            break
    limit = CreditMux()
    limit.feed(b"".join(b"D 0 -99\n" for _ in range(count)))
    snap = limit.switch_reader()
    check("maximal in-budget handoff is accepted",
          len(snap) <= MAX_CARRY_BYTES, "(%d tokens, %d bytes)"
          % (count, len(snap)))
    observe("max queued tokens in a 192-byte handoff", count)
    observe("that snapshot size (bytes)", len(snap))


def test_snapshot_state_roundtrip():
    print("[8] snapshot preserves partial lines, queued tokens and credit")
    # Lane 0 receives 3 credit then one deposit (token 1 emits, 2 credit left).
    # Lane 1 receives a deposit with no credit (stays queued), then 2 credit:
    # the queued token drains immediately, leaving 1 credit behind.
    mux = CreditMux()
    mux.feed("C 0 3\nD 0 1\nD 1 -7\nC 1 2\n")
    check("queued token drains the instant credit arrives",
          mux.queues == [[], []] and mux.credit == [2, 1])
    mux.feed("D 1")                              # partial line, no newline
    snap = mux.switch_reader()
    restored = CreditMux.restore(snap, wire_offset=mux.offset)
    check("partial line is carried unprocessed", bytes(restored._buf) == b"D 1")
    check("empty queues are preserved", restored.queues == [[], []])
    check("credit balances are preserved", restored.credit == [2, 1])

    block = restored.feed(" 55\nD 0 2\nD 0 3\nD 0 4\n")
    # Partial deposit completes to token 55 lane1 (uses the 1 waiting credit);
    # lane 0 has credit 2 for the three new deposits.
    check("restored connection continues with correct credit semantics",
          block == [[32, ["token", 1, 55]],
                    [38, ["token", 0, 2]],
                    [44, ["token", 0, 3]]], str(block))
    check("one lane-0 token remains un-emitted", restored.queues[0] == [4])

    # A snapshot with queued tokens round-trips their values and order.
    q = CreditMux()
    q.feed("D 0 -3\nD 0 42\nD 1 7\n")
    snap2 = q.switch_reader()
    q2 = CreditMux.restore(snap2, wire_offset=q.offset)
    check("queued un-emitted tokens survive the handoff in order",
          q2.queues == [[-3, 42], [7]], str(q2.queues))
    block = q2.feed("C 0 2\nC 1 1\n")
    check("handoff tokens drain with freshly added credit",
          block == [[26, ["token", 0, -3]],
                    [26, ["token", 0, 42]],
                    [32, ["token", 1, 7]]], str(block))


def test_encoding_helpers_and_edges():
    print("[9] vint / zigzag helpers and protocol edge cases")
    for x in [0, 1, 127, 128, 300, 16384, 2 ** 31, 2 ** 40]:
        encoded = vint(x)
        value, pos = read_vint(encoded, 0)
        check("vint roundtrip %d" % x, value == x and pos == len(encoded))
    for x in list(range(-100, 101)) + [-(2 ** 31), 2 ** 31 - 1]:
        check("zigzag roundtrip %d" % x, unzigzag(zigzag(x)) == x)

    mux = CreditMux()
    check("empty feed is a no-op", mux.feed(b"") == [] and mux.events == [])
    check("None feed is a no-op", mux.feed(None) == [])
    mux.feed("D 0 0\nD 1 -1\n")
    check("stream without trailing credit emits nothing", mux.events == [])
    check("data with no trailing newline stays buffered",
          mux.feed("C 0 ") == [] and bytes(mux._buf) == b"C 0 ")

    # Completing the pending row with amount 0 can never emit a token.
    mux.feed("0\n")
    check("zero credit emits nothing", mux.events == [])
    check("zero credit leaves the deposit queued", mux.queues[0] == [0])
    bad = False
    try:
        mux.feed("X 0 1\n")
    except ValueError:
        bad = True
    check("unknown record is rejected", bad)


def main():
    print("project root: %s" % ROOT)
    print("interpreter: %s" % sys.executable)
    print("MAX_CARRY_BYTES = %d\n" % MAX_CARRY_BYTES)
    for test in (test_reference_replay,
                 test_many_seeds_and_chunkings,
                 test_block_immediacy,
                 test_starved_lane_does_not_block_ready_lane,
                 test_mid_row_reader_switch,
                 test_random_switch_equivalence,
                 test_carry_budget_and_overflow,
                 test_snapshot_state_roundtrip,
                 test_encoding_helpers_and_edges):
        try:
            test()
        except Exception:  # noqa: BLE001 - report any crash as a failure
            FAILURES.append(test.__name__)
            traceback.print_exc()
        print()

    print("=" * 68)
    print("observed metrics")
    for label, value in OBSERVATIONS:
        print("  %-48s %s" % (label, value))
    print("-" * 68)
    if FAILURES:
        print("FAILED %d check group(s): %s" % (len(FAILURES),
                                                ", ".join(FAILURES)))
        print("passed checks: %d" % PASS)
        sys.exit(1)
    print("ALL CHECKS PASSED (%d assertions)" % PASS)
    sys.exit(0)


if __name__ == "__main__":
    main()
