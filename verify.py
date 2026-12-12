"""Local verification entry point.

Run with:  /usr/local/bin/python3 verify.py

Checks the P17 stream framer (framer.Framer) against the reference
material in P17.py.  Every check prints its observed values and the
script exits non-zero if anything disagrees with the reference.
"""

import base64
import json
import random
import sys

import P17
from framer import Framer, MAX_TRANSFER_BYTES, ProtocolError, hand_off

RECORDS = 109
SEED = 17
observations = []
failures = []


def check(name, ok, detail):
    observations.append((name, detail, bool(ok)))
    if not ok:
        failures.append(name)


def reference_stream(records=RECORDS, seed=SEED):
    pack = P17.hex_frames(random.Random(seed), records)
    return bytes(pack.data), list(pack.events)


def main():
    wire, ref_events = reference_stream()
    kinds = {}
    for _, event in ref_events:
        key = tuple(event) if event[0] != "frame" else ("frame",)
        kinds[key] = kinds.get(key, 0) + 1

    # ---- 1. whole-stream decoding equals the reference exactly --------
    framer = Framer()
    whole_events = framer.feed(wire)
    check(
        "whole stream events identical to reference",
        whole_events == ref_events,
        "got %d events, reference %d; kinds=%s"
        % (len(whole_events), len(ref_events), kinds),
    )
    check(
        "whole stream consumes every byte once",
        framer.offset == len(wire) and framer.pending_bytes == 0,
        "offset=%d wire_len=%d pending=%d"
        % (framer.offset, len(wire), framer.pending_bytes),
    )

    # ---- 2. byte-at-a-time: half frames must never appear early -------
    slow = Framer()
    got = []
    max_emitted_per_byte = 0
    for index, byte in enumerate(wire):
        emitted = slow.feed(bytes([byte]))
        max_emitted_per_byte = max(max_emitted_per_byte, len(emitted))
        for event in emitted:
            # every event ends at or before the byte just received
            if event[0] > index + 1:
                check("event never runs ahead of received bytes", False,
                      "event offset %d at byte %d" % (event[0], index + 1))
        got.extend(emitted)
    check(
        "byte-at-a-time decoding identical to reference",
        got == ref_events,
        "events=%d, max events emitted on one byte=%d"
        % (len(got), max_emitted_per_byte),
    )

    # ---- 3. every cut point: receiver restart, <=96 bytes, no replay --
    max_transfer = 0
    replay_ok = True
    all_cuts_ok = True
    failing_cut = None
    for cut in range(len(wire) + 1):
        first = Framer()
        before = first.feed(wire[:cut])
        pending_before = first.pending_bytes
        confirmed_offset = first.offset
        second, raw = hand_off(first)
        max_transfer = max(max_transfer, len(raw))
        if len(raw) > MAX_TRANSFER_BYTES:
            all_cuts_ok = False
            failing_cut = cut
            break
        # At handoff the replacement must resume at exactly the confirmed
        # offset and receive only the unconsumed tail (no re-reads).
        if second.offset != confirmed_offset or len(raw) != pending_before:
            replay_ok = False
            failing_cut = cut
            break
        # The replacement keeps the same global byte counter, so the
        # concatenated event stream must match the reference exactly,
        # including offsets.
        after = second.feed(wire[cut:])
        if before + after != ref_events:
            all_cuts_ok = False
            failing_cut = cut
            break
        # Half frames may never leave early; only events ending at or
        # before the cut were consumable by the first receiver.
        if any(event[0] > cut for event in before):
            all_cuts_ok = False
            failing_cut = cut
            break
    check(
        "all %d cut points reproduce the exact reference event stream"
        % (len(wire) + 1),
        all_cuts_ok,
        ("cuts tested=%d, first failing cut=%s"
         % (len(wire) + 1, failing_cut)) if failing_cut is not None
        else "cuts tested=%d" % (len(wire) + 1),
    )
    check(
        "confirmed raw bytes are never re-read by the replacement receiver",
        replay_ok,
        "replacement resumes at the confirmed offset on every cut",
    )
    check(
        "largest receiver handoff stays inside the per-channel budget",
        max_transfer <= MAX_TRANSFER_BYTES,
        "largest transferred tail=%d bytes (limit %d)"
        % (max_transfer, MAX_TRANSFER_BYTES),
    )

    # ---- 4. cut specifically inside a half length header --------------
    header_cuts = [pos + 2 for pos in range(0, len(wire) - 3, 1)]
    half_header_ok = True
    for cut in header_cuts:
        first = Framer()
        before = first.feed(wire[:cut])
        second, _ = hand_off(first)
        after = second.feed(wire[cut:])
        if before + after != ref_events:
            half_header_ok = False
            break
        if any(e[0] > cut for e in before):
            half_header_ok = False
            break
    check(
        "switching with a half length header never emits the frame early",
        half_header_ok,
        "mid-header cut points tested=%d" % len(header_cuts),
    )

    # ---- 5. many independent channels with random chunking/restarts ---
    rng = random.Random(20261212)
    channels = []
    multi_ok = True
    multi_detail = []
    for channel in range(8):
        cwire, cev = reference_stream(records=20 + channel, seed=100 + channel)
        fr = Framer()
        collected = []
        pos = 0
        while pos < len(cwire):
            step = rng.randrange(1, 7)
            collected.extend(fr.feed(cwire[pos:pos + step]))
            pos += step
            if rng.random() < 0.12 and pos < len(cwire):
                fr, _ = hand_off(fr)
        if collected != cev or fr.pending_bytes != 0:
            multi_ok = False
            break
        channels.append((channel, len(cev)))
        multi_detail.append("ch%d:%d events" % (channel, len(cev)))
    check("8 independent channels survive random chunks and restarts",
          multi_ok, ", ".join(multi_detail))

    # ---- 6. adversarial payload: embedded 0000 must never be a flush --
    # Reproduces the gateway symptom directly: the data payload contains
    # four zeroes, the receiver is restarted on a half header, and the
    # following ordinary empty frame must still decode as a frame rather
    # than as a flush (refresh) event.
    payload = b"0000" * 8
    adversarial = (
        format(4 + len(payload), "04x").encode("ascii") + payload
        + b"0004"          # ordinary empty data frame
        + b"0000"          # genuine flush marker
    )
    adv = Framer()
    # restart right in the middle of the data frame's length header
    adv.feed(adversarial[:2])
    adv, _ = hand_off(adv)
    adv_events = adv.feed(adversarial[2:])
    expected_adv = [
        [4 + len(payload), ["frame", payload.hex()]],
        [8 + len(payload), ["frame", ""]],
        [12 + len(payload), ["flush"]],
    ]
    embedded_markers = adversarial.count(b"0000")
    check(
        "embedded four-zero payload is not decoded as flush",
        adv_events == expected_adv and adv.offset == len(adversarial),
        "embedded 0000 runs=%d, events=%s"
        % (embedded_markers, adv_events),
    )

    # ---- 7. observed properties of the 109-group reference ------------
    real_flush = sum(1 for e in ref_events if e[1] == ["flush"])
    check(
        "109 groups yield exactly 364 data/refresh/checkpoint events",
        len(ref_events) == 364
        and kinds.get(("frame",)) == 218
        and kinds.get(("checkpoint",)) == 109
        and real_flush == 37,
        "total=%d frame=%d checkpoint=%d flush=%d"
        % (len(ref_events), kinds.get(("frame",), 0),
           kinds.get(("checkpoint",), 0), real_flush),
    )
    check(
        "length framing ignores the 122 non-marker four-zero occurrences",
        wire.count(b"0000") == 159 and real_flush == 37,
        "wire '0000' occurrences=%d, real flush events=%d, embedded=%d"
        % (wire.count(b"0000"), real_flush,
           wire.count(b"0000") - real_flush),
    )

    # ---- 8. malformed header is rejected, not guessed at --------------
    bad = Framer()
    try:
        bad.feed(b"0003")
        rejected = False
    except ProtocolError:
        rejected = True
    check("invalid header value 2/3 is rejected", rejected,
          "feed(b'0003') raised ProtocolError=%s" % rejected)

    print(json.dumps({
        "wire_base64": base64.b64encode(wire).decode("ascii"),
        "wire_length": len(wire),
        "event_kinds": {",".join(k): v for k, v in kinds.items()},
        "real_flush_events": real_flush,
        "wire_zero_marker_occurrences": wire.count(b"0000"),
        "max_handoff_transfer_bytes": max_transfer,
        "transfer_limit_bytes": MAX_TRANSFER_BYTES,
        "checks": [
            {"name": n, "ok": ok, "detail": d}
            for n, d, ok in observations
        ],
    }, indent=2, ensure_ascii=False))

    if failures:
        print("FAILED: %d check(s): %s" % (len(failures), "; ".join(failures)),
              file=sys.stderr)
        return 1
    print("ALL %d CHECKS PASSED" % len(observations))
    return 0


if __name__ == "__main__":
    sys.exit(main())
