#!/usr/local/bin/python3
"""Local verification entry for the P13 subtitle-replay task.

Run exactly as the task requests::

    /usr/local/bin/python3 verify.py

The script:

1. keeps using the published reference material ``P13.py`` (its CLI is run as
   a real local process and its generator is imported as the oracle);
2. checks full-replay equivalence for the 109-cue fixture (seed 17) and
   additional seeds/counts across byte-at-a-time, fixed-size (including 192)
   and random chunking;
3. proves cues are emitted at their sealing blank line -- no wait for the next
   byte -- including the pause-at-every-blank-line scenario and the last cue;
4. proves the NOTE decoy timeline and in-body arrows never create cues;
5. exhaustively resumes from every byte offset of the 109-cue wire with the
   192-byte continuation budget and checks zero phantom hints;
6. runs the mid-NOTE read-end handoff with weakref/GC release proof for the
   old connection and its input;
7. exercises a real loopback TCP replay with connection handoff and teardown.

All observations are printed as ``OBS key=value`` lines.  Any failed check
makes the process exit non-zero.  Only the local workspace and local processes
are used; the standard library plus the project package are sufficient.
"""

from __future__ import annotations

import base64
import gc
import json
import random
import socket
import subprocess
import sys
import time
import weakref
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from cue_replay import (  # noqa: E402
    RESUME_BYTE_BUDGET,
    ReplayServer,
    StreamingCueParser,
    byte_chunks,
    connect_start,
    fixed_chunks,
    load_fixture,
    mid_note_handoff_scenario,
    mid_note_handoff_offsets,
    parse_wire,
    pause_at_each_seal,
    random_chunks,
    read_exact,
    read_until_eof,
    resume_report,
    run_replay,
    seal_offsets,
)

FAILURES: list[tuple[str, str]] = []
OBSERVATIONS: list[tuple[str, object, str]] = []
CHECK_COUNT = 0


def check(cond: bool, name: str, detail: str = "") -> bool:
    global CHECK_COUNT
    CHECK_COUNT += 1
    if cond:
        print(f"[PASS] {name}")
    else:
        print(f"[FAIL] {name} :: {detail}")
        FAILURES.append((name, detail))
    return bool(cond)


def obs(key: str, value: object, unit: str = "") -> None:
    OBSERVATIONS.append((key, value, unit))
    print(f"OBS {key}={value}{unit}")


def section(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def oracle_seals(events) -> list[int]:
    return [int(off) for off, _ in events]


def assert_full_match(name: str, wire: bytes, events, cues, extra: str = "") -> bool:
    ok_count = check(len(cues) == len(events),
                     f"{name}: cue count {len(cues)} == oracle {len(events)}",
                     extra or f"got {len(cues)}")
    bad = []
    for i, (cue, ev) in enumerate(zip(cues, events)):
        if not cue.matches_event(ev):
            bad.append((i, cue.cue_id, ev[1][1], cue.seal_offset, ev[0]))
    ok_match = check(not bad, f"{name}: every cue id/timing/body/offset matches P13",
                      f"mismatches={bad[:3]}")
    ids_ok = check(all(c.cue_id == ev[1][1] for c, ev in zip(cues, events)),
                    f"{name}: cue order and identifiers identical")
    return ok_count and ok_match and ids_ok


def main() -> int:
    started = time.monotonic()
    print(f"verify.py interpreter: {sys.executable} ({sys.version.split()[0]})")
    print(f"workspace: {ROOT}")

    # --------------------------------------------------------------- 1. P13
    section("1. Reference material P13.py -- real CLI run and oracle loading")
    p13_path = ROOT / "P13.py"
    check(p13_path.exists(), "P13.py preserved in project root", str(p13_path))

    cli = subprocess.run(
        [sys.executable, str(p13_path), "109", "17"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=60,
    )
    check(cli.returncode == 0, "P13.py 109 17 exits 0", cli.stderr[-500:])
    cli_payload = json.loads(cli.stdout)
    cli_wire = base64.b64decode(cli_payload["wire_base64"])
    cli_events = cli_payload["events"]
    obs("p13_cli_records", 109)
    obs("p13_cli_seed", 17)
    obs("p13_cli_wire_bytes", len(cli_wire), "B")
    obs("p13_cli_events", len(cli_events))

    wire, events = load_fixture(109, 17)
    check(bytes(wire) == cli_wire,
          "in-process P13.subtitle_rows equals P13.py CLI wire_base64")
    check([list(e) for e in events] == [list(e) for e in cli_events],
          "in-process oracle events equal P13.py CLI events")
    obs("fixture_wire_bytes", len(wire), "B")
    obs("fixture_cues", len(events))
    check(len(wire) == 9081 and len(events) == 109,
          "headline fixture is the same 109-cue replay (seed 17, 9081 bytes)")

    # Also exercise the project CLI as a real local process.
    proj_cli = subprocess.run(
        [sys.executable, "-m", "cue_replay", "109", "17", "--chunk", "1"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=60,
    )
    check(proj_cli.returncode == 0, "python -m cue_replay 109 17 exits 0",
          proj_cli.stderr[-500:])
    proj_json = json.loads(proj_cli.stdout)
    check(proj_json["all_match"] is True and proj_json["parsed_cues"] == 109,
          "project CLI reports all 109 cues matching the oracle",
          json.dumps({k: proj_json.get(k) for k in ("parsed_cues", "mismatches")},
                     ensure_ascii=False))
    obs("project_cli_max_retained_bytes", proj_json["max_retained_bytes"], "B")

    seals = oracle_seals(events)
    obs("oracle_first_seal_offset", seals[0], "B")
    obs("oracle_last_seal_offset", seals[-1], "B")

    # --------------------------------------------- 2. Full parse, many chunkings
    section("2. Full replay equivalence across chunking strategies and seeds")

    # 2a. One-shot parse.
    cues_one = parse_wire(wire)
    assert_full_match("one-shot parse (109/17)", wire, events, cues_one)

    # 2b. Byte-at-a-time with emission-position capture (the strict timing test).
    byte_result = run_replay(wire, byte_chunks(wire), record_emission_positions=True)
    assert_full_match("byte-at-a-time replay", wire, events, byte_result.cues)
    check(byte_result.emission_positions == seals,
          "each cue is emitted in the feed that consumes its seal newline "
          "(emission position == P13 event offset)",
          f"first positions={byte_result.emission_positions[:3]} "
          f"expected={seals[:3]}")
    delay = [pos - seal for pos, seal in
             zip(byte_result.emission_positions, seals)]
    obs("emission_delay_bytes_max", max(delay), "B")
    check(max(delay) == 0 and all(d >= 0 for d in delay),
          "zero byte delay between seal and availability (no wait for next byte)")
    obs("bytewise_feed_calls", byte_result.feed_calls)
    obs("bytewise_peak_retained_bytes", byte_result.max_retained_bytes, "B")
    check(byte_result.max_retained_bytes <= RESUME_BYTE_BUDGET,
          f"byte-wise reassembly buffer stays within {RESUME_BYTE_BUDGET} bytes",
          f"peak={byte_result.max_retained_bytes}")

    # 2c. Fixed chunks of exactly 192 and other sizes.
    for size in (1, 2, 7, 16, 64, 192, 256, 4096):
        res = run_replay(wire, fixed_chunks(wire, size))
        assert_full_match(f"fixed chunks size={size}", wire, events, res.cues)
    obs("fixed_chunk_sizes_tested", "1,2,7,16,64,192,256,4096")

    # 2d. Deterministic random cuts.
    rng = random.Random(20261212)
    for trial in range(20):
        res = run_replay(wire, random_chunks(wire, rng, max_size=47))
        if len(res.cues) != 109 or any(not c.matches_event(e)
                                        for c, e in zip(res.cues, events)):
            check(False, f"random chunk trial {trial} matches oracle",
                  f"cues={len(res.cues)}")
            break
    else:
        check(True, "20 seeded random-cut replays (max 47 B) all match oracle")

    # 2e. Additional seeds / record counts prove grammar generality.
    for recs, seed in [(4, 17), (1, 11), (37, 7), (109, 0), (109, 42), (109, 999)]:
        w2, e2 = load_fixture(recs, seed)
        r2 = run_replay(w2, random_chunks(w2, random.Random(seed + 1), max_size=31))
        assert_full_match(f"fixture n={recs} seed={seed}", w2, e2, r2.cues)

    # --------------------------------------------- 3. Pause at blank lines
    section("3. Pause at every blank-line seal -- cue already readable")
    pause_obs = pause_at_each_seal(wire, seals)
    check(len(pause_obs) == 109, "109 seal pauses observed")
    check(all(p["emitted_at_seal"] for p in pause_obs),
          "at every seal pause the corresponding cue is already emitted")
    counts = [p["cues_after_pause"] for p in pause_obs]
    check(counts == list(range(1, 110)),
          "cue count after successive seal pauses is exactly 1..109")
    obs("pause_cues_at_first_seal", pause_obs[0]["cues_after_pause"])
    obs("pause_cues_at_last_seal", pause_obs[-1]["cues_after_pause"])
    obs("pause_last_cue_id", pause_obs[-1]["last_cue_id"])

    # The exact "last cue waits for the next byte" regression: withhold the final
    # sealing newline; the fresh parser over the prefix has sealed only cue-0..
    # cue-107 and cue-108's block is still open.  The final seal byte itself
    # emits cue-108 -- no following (next-block) byte is required.
    p = StreamingCueParser()
    prefix_produced = p.feed(wire[:-1])
    check(len(p.cues) == 108
          and [c.cue_id for c in prefix_produced] == [f"cue-{i}" for i in range(108)]
          and p.cues[-1].cue_id == "cue-107"
          and any(text == "one" for text, _start in p._block),
          "without the final seal newline only cue-0..cue-107 are readable and "
          "cue-108 stays in its open block")
    final = p.feed(wire[-1:])
    check(len(p.cues) == 109 and len(final) == 1 and final[0].cue_id == "cue-108"
          and final[0].seal_offset == len(wire),
          "the final seal byte itself emits cue-108 (no following byte needed)")
    obs("last_cue_emitted_at_offset", p.cues[-1].seal_offset, "B")
    obs("wire_total_bytes", len(wire), "B")

    # --------------------------------------------- 4. Decoys and arrows
    section("4. NOTE decoy timeline and in-body arrows never become cues")
    note_decoy = b"NOTE draft\n00:01 --> 00:03\nlabel\n\n"
    decoy_count = wire.count(note_decoy)
    obs("note_decoy_blocks_in_wire", decoy_count)
    check(decoy_count == 109, "wire contains exactly 109 NOTE blocks with the "
                               "timeline-looking decoy line")
    parser_full = StreamingCueParser()
    parser_full.feed(wire)
    st = parser_full.stats.as_dict()
    obs("parser_timing_like_lines", st["timing_like_lines"])
    obs("parser_arrow_lines", st["arrow_lines"])
    obs("parser_note_blocks", st["note_blocks"])
    obs("parser_cue_blocks", st["cue_blocks"])
    expected_arrow_lines = decoy_count + 109 + sum(
        1 for ev in events for line in ev[1][3] if "-->" in line
    )
    check(st["timing_like_lines"] == 2 * 109,
          "exactly the 109 decoy + 109 real timing lines look like timings; "
          "body arrows do not match the timing grammar")
    check(st["arrow_lines"] == expected_arrow_lines,
          "every '-->' line is accounted for (decoy + timings + body arrows)",
          f"got {st['arrow_lines']} expected {expected_arrow_lines}")
    check(st["cue_blocks"] == 109 and st["note_blocks"] == 109,
          "parser classified 109 cue blocks and 109 NOTE blocks, nothing else")
    check(all(c.cue_id.startswith("cue-") and c.cue_id != "00:01 --> 00:03"
              for c in parser_full.cues),
          "no cue id is the NOTE decoy timeline")
    body_arrow_cues = [c.cue_id for c in parser_full.cues
                       if any("-->" in line for line in c.body)]
    obs("cues_with_arrow_body_lines", len(body_arrow_cues))
    check(len(body_arrow_cues) > 0, "fixture really contains arrow-bearing bodies")
    # Arrow body lines are preserved verbatim.
    arrow_ok = all(
        any(line == "text --> word" for line in c.body)
        for c in parser_full.cues if c.cue_id in {
            ev[1][1] for ev in events if "text --> word" in ev[1][3]
        }
    )
    check(arrow_ok, "body lines containing '-->' are preserved as body text")

    # Boundary / adversarial mini-streams.
    mini = (
        b"NOTE draft\n00:01 --> 00:03\nlabel\n\n"
        b"cue-x\n1:02 --> 1:05\na --> b\nplain\n\n"
    )
    mini_cues = parse_wire(mini)
    check(len(mini_cues) == 1 and mini_cues[0].cue_id == "cue-x"
          and mini_cues[0].timing == "1:02 --> 1:05"
          and mini_cues[0].body == ("a --> b", "plain")
          and mini_cues[0].seal_offset == len(mini),
          "crafted block: arrow body preserved, decoy NOTE ignored, seal offset exact",
          str([c.to_event() for c in mini_cues]))

    for name, blob in [
        ("decoy only", b"NOTE draft\n00:01 --> 00:03\nlabel\n\n"),
        ("timing line alone", b"00:01 --> 00:03\n"),
        ("arrow body block", b"text --> word\ntext --> word\n\n"),
        ("cue header without timing", b"cue-broken\nhello\nworld\n\n"),
        ("empty stream", b""),
        ("only blank lines", b"\n\n\n"),
    ]:
        got = parse_wire(blob)
        check(got == [], f"no phantom cue from {name}", f"got {[c.cue_id for c in got]}")

    crlf = b"NOTE draft\r\n00:01 --> 00:03\r\nlabel\r\n\r\n" \
           b"cue-crlf\r\n2:03 --> 2:09\r\narrow --> here\r\n\r\n"
    crlf_cues = parse_wire(crlf)
    check(len(crlf_cues) == 1 and crlf_cues[0].body == ("arrow --> here",)
          and crlf_cues[0].seal_offset == len(crlf),
          "CRLF-framed variant parses with exact byte seal offset")

    unicode_text = "cue-标注\n0:01 --> 0:03\n字幕 --> 箭头\n\n".encode("utf-8")
    uc = parse_wire(unicode_text)
    check(len(uc) == 1 and uc[0].cue_id == "cue-标注"
          and uc[0].body == ("字幕 --> 箭头",),
          "UTF-8 identifiers and arrow body lines round-trip")

    # --------------------------------------------- 5. Arbitrary-byte resume
    section(f"5. Resume from every byte offset with budget <= {RESUME_BYTE_BUDGET} B")
    t0 = time.monotonic()
    report = resume_report(wire, events, budget=RESUME_BYTE_BUDGET)
    resume_elapsed = time.monotonic() - t0
    rd = report.as_dict()
    obs("resume_offsets_tested", report.offsets_tested)
    obs("resume_budget_bytes", report.budget, "B")
    obs("resume_max_distance_to_seal", report.max_resync_distance, "B")
    obs("resume_worst_offset", report.max_resync_offset, "B")
    obs("resume_max_retained_bytes", report.max_retained_bytes, "B")
    obs("resume_suffix_exact_offsets", report.suffix_ok)
    obs("resume_phantom_count", report.phantom_count)
    obs("resume_analysis_elapsed_s", round(resume_elapsed, 3), "s")
    check(report.offsets_tested == len(wire),
          f"all {len(wire)} byte offsets exercised")
    check(report.all_offsets_within_budget,
          f"from every offset a block seal is reached within {RESUME_BYTE_BUDGET} bytes",
          f"max={report.max_resync_distance} at {report.max_resync_offset}")
    check(report.max_resync_distance <= RESUME_BYTE_BUDGET,
          "observed worst resync distance satisfies the 192-byte metric")
    check(report.phantom_count == 0 and not report.mismatched,
          "resuming at any byte yields only genuine cues with exact payloads/offsets",
          f"mismatches={report.mismatched[:3]}")
    check(report.suffix_ok == report.offsets_tested,
          "for every offset the emitted suffix equals exactly the oracle cues "
          "whose blocks start at/after that offset")
    check(report.max_retained_bytes <= RESUME_BYTE_BUDGET,
          "resume parser working buffer never exceeds the 192-byte budget")

    # --------------------------------------------- 6. Mid-NOTE handoff + release
    section("6. Switch read end inside a NOTE -- handoff correctness and release")
    for cue_index in (0, 3, 55, 108):
        note_start, decoy_start, k, cue_start = mid_note_handoff_offsets(
            wire, events, cue_index)
        check(note_start <= k < cue_start,
              f"handoff point for cue-{cue_index} is inside its NOTE block "
              f"(note={note_start}, k={k}, cue_start={cue_start})")
        scenario = mid_note_handoff_scenario(
            wire, k, chunk_size_before=192, chunk_size_after=1)
        ids_a = [c.cue_id for c in scenario["cues_a"]]
        ids_b = [c.cue_id for c in scenario["cues_b"]]
        expected_a = [f"cue-{i}" for i in range(cue_index)]
        expected_b = [f"cue-{i}" for i in range(cue_index, 109)]
        check(ids_a == expected_a,
              f"handoff@cue-{cue_index} NOTE: old reader A saw exactly {cue_index} "
              "prior cues", f"got tail={ids_a[-2:]}")
        check(ids_b == expected_b,
              f"handoff@cue-{cue_index} NOTE: new reader B saw exactly the "
              f"{109 - cue_index} suffix cues with no phantom",
              f"got head={ids_b[:2]} tail={ids_b[-1:]}")
        union = ids_a + ids_b
        check(len(union) == 109 and len(set(union)) == 109
              and set(union) == {f"cue-{i}" for i in range(109)},
              f"handoff@cue-{cue_index}: A+B union is the complete unique replay")
        # Payload/offset integrity of B's cues against the oracle.
        by_id = {ev[1][1]: ev for ev in events}
        integrity = all(c.matches_event(by_id[c.cue_id]) for c in scenario["cues_b"])
        check(integrity, f"handoff@cue-{cue_index}: every B cue matches P13 exactly")
        check(scenario["old_connection_alive_after_gc"] is False,
              f"handoff@cue-{cue_index}: old ReadEnd connection collected after handoff+gc")
        check(scenario["old_parser_alive_after_gc"] is False,
              f"handoff@cue-{cue_index}: old parser/input state released after handoff+gc")
        check(scenario["manager_retired_alive"] == 0,
              f"handoff@cue-{cue_index}: manager holds no strong old connection")
        obs(f"handoff_cue{cue_index}_offset", k, "B")

    # Focused weakref/resource test with explicit receive buffer state.
    from cue_replay import HandoffManager
    mgr = HandoffManager(wire)
    a = mgr.open(0, "focus-A")
    a.receive(wire[:266])  # parked two bytes into the cue-3 NOTE decoy line
    parser_ref = weakref.ref(a.parser)
    buf_ref_holder = a.receive_buffer
    check(len(a.cues) == 3 and len(a.receive_buffer) == 0,
          "focused handoff: reader A has cues 0..2 and its queue drained")
    b = mgr.handoff(266, "focus-B")
    check(a.closed and a.parser is None and len(a.receive_buffer) == 0,
          "close() marks old end closed and drops parser + input buffer")
    a_ref = weakref.ref(a)
    del a
    del buf_ref_holder
    gc.collect()
    check(a_ref() is None and parser_ref() is None,
          "old connection object and its parser are garbage collected after handoff")
    check(mgr.active is b and b.start_offset == 266,
          "manager active read end is the new reader positioned at 266")
    tail_cues = b.receive(wire[266:])
    check(len(b.cues) == 106 and all(c.cue_id == f"cue-{i}" for i, c in
                                     enumerate(b.cues, start=3)),
          "focused handoff: B continues with cue-3..cue-108 (106 cues)")
    mgr.close_all()
    check(b.closed and mgr.active is None, "manager.close_all releases the active end")

    # --------------------------------------------- 7. Real loopback TCP handoff
    section("7. Real loopback TCP replay + connection handoff / teardown")
    tcp_ok = True
    tcp_detail = ""
    try:
        k = mid_note_handoff_offsets(wire, events, 3)[2]
        server = ReplayServer(wire).start()
        obs("tcp_server_port", server.address[1])
        try:
            conn_a = connect_start(server, 0)
            prefix_a = read_exact(conn_a, k)
            check(len(prefix_a) == k, "TCP reader A received exactly the mid-NOTE prefix",
                  f"got {len(prefix_a)} expected {k}")
            cues_a_tcp = parse_wire(prefix_a)
            check([c.cue_id for c in cues_a_tcp] == ["cue-0", "cue-1", "cue-2"],
                  "TCP A parses the three sealed cues before the NOTE-3 switch point")
            conn_a.close()

            # Wait for the server handler to release the old connection.
            deadline = time.monotonic() + 5.0
            while server.active_connections > 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            obs("tcp_active_conns_after_A_close", server.active_connections)
            check(server.active_connections == 0,
                  "old TCP connection is removed from the server's connection set "
                  "after the read-end switch")

            conn_b = connect_start(server, k)
            tail_b = read_until_eof(conn_b)
            conn_b.close()
            obs("tcp_B_bytes", len(tail_b), "B")
            check(len(tail_b) == len(wire) - k,
                  "TCP B received exactly wire[k:] (resume at arbitrary byte)")
            cues_b_tcp = parse_wire(tail_b, start_offset=k)
            check(len(cues_b_tcp) == 106
                  and [c.cue_id for c in cues_b_tcp] == [f"cue-{i}" for i in range(3, 109)],
                  "TCP B resumes with cue-3..cue-108 and no phantom hints")
            by_id = {ev[1][1]: ev for ev in events}
            check(all(c.matches_event(by_id[c.cue_id]) for c in cues_b_tcp),
                  "TCP B cues match P13 offsets/payloads")

            conn_c = connect_start(server, 0)
            full_c = read_until_eof(conn_c)
            conn_c.close()
            cues_c_tcp = parse_wire(full_c)
            assert_full_match("TCP full replay connection", wire, events, cues_c_tcp)

            deadline = time.monotonic() + 5.0
            while server.active_connections > 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            check(server.active_connections == 0,
                  "all TCP connections released after replay")
        finally:
            server.stop()
            alive_handlers = [t for t in server.handler_threads if t.is_alive()]
            check(not alive_handlers, "all TCP handler threads have exited on stop",
                  f"alive={len(alive_handlers)}")
    except OSError as exc:  # pragma: no cover - environment without loopback
        tcp_ok = False
        tcp_detail = repr(exc)
        check(False, "loopback TCP handoff scenario", tcp_detail)
    obs("tcp_handoff_verified", tcp_ok)

    # --------------------------------------------------------------- summary
    elapsed = time.monotonic() - started
    obs("verify_elapsed_s", round(elapsed, 3), "s")
    print("\n" + "=" * 78)
    print(f"CHECKS: {CHECK_COUNT - len(FAILURES)} passed, {len(FAILURES)} failed")
    print("HEADLINE OBSERVATIONS:")
    for key, value, unit in OBSERVATIONS:
        print(f"  - {key} = {value}{unit}")
    if FAILURES:
        print("\nVERIFY FAILED:")
        for name, detail in FAILURES:
            print(f"  * {name} {('-- ' + detail) if detail else ''}")
        return 1
    print("\nVERIFY OK: 109-cue replay matches P13; seal-immediate emission; "
          "192-byte arbitrary-offset resume; handoff releases old connection.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
