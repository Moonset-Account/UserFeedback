#!/usr/bin/env python3
"""Local verification entry point for the P27 s-expression reader.

Run with:  /usr/local/bin/python3 verify.py

The script drives the public reference material ``P27.py`` to obtain wire
bytes and the reference event list, then checks the project implementation
(``sexpr_reader.py``) against it for text content, ordering, delivery
invariance, immediate reporting of sealed lists, and bounded (<= 128 byte)
resumption.  Every check prints the observed values it compared; a failing
check makes the process exit non-zero.
"""

from __future__ import annotations

import base64
import json
import os
import random
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from sexpr_reader import (  # noqa: E402
    MAX_STATE_BYTES,
    StateTooLarge,
    StreamReader,
    parse_events,
)

PYTHON = sys.executable
REFERENCE = os.path.join(HERE, "P27.py")

FAILURES = []


def observe(label, value):
    print("  %-46s %s" % (label, value))


def check(label, condition, detail=""):
    status = "ok" if condition else "FAIL"
    suffix = (" -- " + detail) if detail and not condition else ""
    print("[%s] %s%s" % (status, label, suffix))
    if not condition:
        FAILURES.append(label)
    return condition


def reference(records, seed):
    out = subprocess.run(
        [PYTHON, REFERENCE, str(records), str(seed)],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    payload = json.loads(out)
    return base64.b64decode(payload["wire_base64"]), payload["events"]


def texts(events):
    return [event[1][1] for event in events]


def run_stream(data, chunk_sizes):
    reader = StreamReader()
    events = []
    offset = 0
    for size in chunk_sizes:
        events += reader.feed(data[offset : offset + size])
        offset += size
        if offset >= len(data):
            break
    if offset < len(data):
        events += reader.feed(data[offset:])
    return events, reader


def resume_at(data, cut):
    """Checkpoint after *cut* bytes, then continue with only the rest.

    Only the blob is handed to the new reader; everything else it sees is
    the bytes that arrive after the migration point.
    """
    first = StreamReader()
    before = first.feed(data[:cut])
    state = first.dump_state()
    resumed = StreamReader.from_state(state)
    after = resumed.feed(data[cut:])
    return state, before + after, resumed


def fresh_resume(data, cut):
    """Checkpoint after *cut* bytes, resume, and report kept events only.

    This shows what a migration can rely on: the blob plus later bytes.
    Events completed before the checkpoint are output already delivered.
    """
    first = StreamReader()
    first.feed(data[:cut])
    state = first.dump_state()
    resumed = StreamReader.from_state(state)
    return state, resumed.feed(data[cut:]), resumed


def random_chunks(length, rng, low=1, high=40):
    sizes = []
    left = length
    while left > 0:
        size = rng.randint(low, high)
        sizes.append(size)
        left -= size
    return sizes


# --------------------------------------------------------------- checks
def check_reference_match():
    print("\n1. reference text and order (P27.py output vs reader)")
    cases = [(1, 5), (3, 1), (4, 17), (109, 17), (50, 3), (7, 99)]
    for records, seed in cases:
        wire, expected = reference(records, seed)
        actual = parse_events(wire)
        observe(
            "records=%d seed=%d" % (records, seed),
            "forms=%d/%d identical=%s"
            % (len(actual), len(expected), actual == expected),
        )
        check("reference match %d/%d" % (records, seed), actual == expected)
    wire, expected = reference(109, 17)
    observe("218 list case: forms / bytes", "%d forms / %d bytes" % (len(expected), len(wire)))
    check("full file yields 218 forms", len(expected) == 218)
    check("full file text identical", texts(parse_events(wire)) == texts(expected))


def check_delivery_invariance():
    print("\n2. same bytes, different arrival patterns")
    wire, expected = reference(109, 17)
    rng = random.Random(11)
    ok = True
    trial = -1
    for trial in range(60):
        actual, _ = run_stream(wire, random_chunks(len(wire), rng))
        if actual != expected:
            ok = False
            break
    check("60 random chunkings", ok, "mismatch on trial %d" % trial)
    bytewise, reader = run_stream(wire, [1] * len(wire))
    check("one byte per feed", bytewise == expected)
    textwise = parse_events(wire.decode("utf-8"))
    check("str input equals bytes input", textwise == expected)
    events, _ = run_stream(wire, random_chunks(len(wire), rng, 1, 1))
    check("delivery never changes text or order", texts(events) == texts(expected))
    observe("forms recovered byte-by-byte", len(bytewise))


def check_sealed_list_no_lookahead():
    print("\n3. sealed top-level list reported with the connection idle")
    wire, expected = reference(4, 17)
    ok = True
    failing = None
    for index, form in enumerate(expected):
        end = form[0]
        reader = StreamReader()
        emitted = reader.feed(wire[:end])   # bytes through this form's ')'
        prefix = expected[: index + 1]
        if emitted != prefix:
            ok, failing = False, end
            observe("prefix mismatch at", "%d: %r vs %r" % (end, emitted[-1:], prefix[-1:]))
            break
        # oscillate the reader over an idle link: no new bytes at all
        for _ in range(3):
            state = reader.dump_state()
            reader = StreamReader.from_state(state)
            if reader.feed(b"") != []:
                ok, failing = False, end
                break
        if not ok:
            break
    check("each form reported in the chunk with its ')'", ok, "end offset %s" % failing)
    observe("forms checked", len(expected))
    last_end = expected[-1][0]
    sealed = StreamReader()
    sealed.feed(wire[:last_end])
    check(
        "final form reported without EOF or trailing delimiter",
        sealed.events == expected,
        "events=%d of %d" % (len(sealed.events), len(expected)),
    )
    observe("events after last ')'", len(sealed.events))


def check_omitted_list_does_not_leak():
    print("\n4. big omitted list: nothing from inside appears in output")
    wire, expected = reference(4, 17)
    leaks = [t for t in texts(parse_events(wire)) if "ignored" in t or "nested" in t]
    check("reference wire leak-free", leaks == [], str(leaks))
    atoms = b" ".join(b"child%d" % i for i in range(20000))
    big = b"#; (" + atoms + b" (inner (deep child))) (kept-one) (kept-two)"
    reader = StreamReader()
    got = reader.feed(big)
    observe("forms from 20000-atom omission", texts(got))
    check(
        "omitted atoms never surface",
        texts(got) == ["(kept-one)", "(kept-two)"],
    )
    check("nested child from omission not reported", all("child" not in t for t in texts(got)))


def check_migration_during_omission():
    print("\n5. migration while the omitted list is still open (<=128 B)")
    atoms = b" ".join(b"atom%d" % i for i in range(20000))
    big = b"#; (" + atoms + b") (kept-one) (kept-two)"
    worst = 0
    ok = True
    for cut in (1, 3, 5, 9, 40, len(big) // 3, len(big) // 2, len(big) - 30):
        state, combined, resumed = resume_at(big, cut)
        worst = max(worst, len(state))
        if texts(combined) != ["(kept-one)", "(kept-two)"] or len(state) > MAX_STATE_BYTES:
            ok = False
            observe("failing cut", "%d -> %r state=%dB" % (cut, texts(combined), len(state)))
    check("eight checkpoint points inside omitted list", ok)
    _, kept, _ = fresh_resume(big, len(big) // 2)
    observe("post-checkpoint forms with blob only", texts(kept))
    check(
        "resume uses blob plus later bytes only",
        texts(kept) == ["(kept-one)", "(kept-two)"],
    )
    observe("largest blob during omission", "%d bytes" % worst)

    wire, expected = reference(109, 17)
    worst_all = 0
    bad = None
    for cut in range(len(wire) + 1):
        state, combined, resumed = resume_at(wire, cut)
        worst_all = max(worst_all, len(state))
        if combined != expected or not resumed.finish() or len(state) > MAX_STATE_BYTES:
            bad = cut
            break
    observe("109-record wire boundaries checked", len(wire) + 1)
    check("resume at every byte boundary reproduces all 218 forms", bad is None, "cut=%s" % bad)
    observe("largest blob over whole wire", "%d bytes (budget %d)" % (worst_all, MAX_STATE_BYTES))

    # a form that was open at the checkpoint must be recoverable from the
    # blob alone plus the bytes that arrive afterwards
    mid = wire.index(b"tag0") + 2  # inside "(tag0 (a b))"
    state, emitted, resumed = fresh_resume(wire, mid)
    observe("mid-form cut offset", "%d (state %d B)" % (mid, len(state)))
    observe("first form after mid-form resume", emitted[:1])
    check(
        "form open at checkpoint reported whole from blob + new bytes",
        emitted == expected,
    )
    check("stream ends cleanly after mid-form resume", resumed.finish() is True)


def check_budget_and_refusal():
    print("\n6. recovery data budget")
    deep = b"#;" * 300
    reader = StreamReader()
    reader.feed(deep)
    state = reader.dump_state()
    observe("300 nested '#;' omissions", "%d bytes" % len(state))
    check("deep omission compresses into budget", len(state) <= MAX_STATE_BYTES)
    clone = StreamReader.from_state(state)
    check("deep omission round-trips", clone.dump_state() == state)
    wide = b"#; (" + b"(x) " * 8000
    reader = StreamReader()
    reader.feed(wide)
    state = reader.dump_state()
    observe("mid 8000-element omitted list", "%d bytes" % len(state))
    check("wide omission stays in budget", len(state) <= MAX_STATE_BYTES)
    huge_visible = StreamReader()
    huge_visible.feed(b"(" + b"x" * 400)
    try:
        huge_visible.dump_state()
        observe("oversized visible form", "accepted")
        check("oversized visible form refused rather than truncated", False)
    except StateTooLarge as exc:
        observe("oversized visible form", "StateTooLarge: %s" % exc)
        check("oversized visible form refused rather than truncated", True)


def check_discard_semantics():
    print("\n7. '#;' discards exactly one datum")
    cases = [
        ("#; (a b) (c)", ["(c)"]),
        ("#;#;1 2 (z)", ["(z)"]),
        ("#; #|c|# (x) (y)", ["(y)"]),
        ("#; ;note\n(x) (y)", ["(y)"]),
        ('#;(a ")" b) (c)', ["(c)"]),
        ("#|c|#(a)", ["(a)"]),
        ("(a #;(x) b)", ["(a #;(x) b)"]),
        ("#;(a (b (c))) (d)", ["(d)"]),
        ("#;(#t) (x)", ["(x)"]),
        ("#;#(1 2) (z)", ["(z)"]),
    ]
    ok = True
    for source, expected in cases:
        got = texts(parse_events(source))
        observe(repr(source), got)
        if got != expected:
            ok = False
    check("discard, comment and string cases", ok)


def main():
    print("verifying sexpr_reader against reference material P27.py")
    check_reference_match()
    check_delivery_invariance()
    check_sealed_list_no_lookahead()
    check_omitted_list_does_not_leak()
    check_migration_during_omission()
    check_budget_and_refusal()
    check_discard_semantics()
    print()
    if FAILURES:
        print("FAILED: %d check(s): %s" % (len(FAILURES), ", ".join(FAILURES)))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
