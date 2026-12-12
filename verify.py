#!/usr/local/bin/python3
"""Local verification entry for the P03 remark-stream task.

Invocation::

    /usr/local/bin/python3 verify.py            # concise report, exit 0/1
    /usr/local/bin/python3 verify.py --verbose  # every individual check

It uses the published reference material ``P03.py`` as the oracle:

  * ``P03.folded_text`` generates wires together with the exact expected
    ``events`` (note name/body plus the byte offset at which each note must
    become visible);
  * the project implementation ``note_stream.py`` is exercised one-shot and
    under every kind of arbitrary chunk segmentation;
  * an independent whole-buffer oracle written from the task statement
    cross-checks names, modes, bodies and publication offsets;
  * visibility timing is checked at byte granularity (a note appears only
    once the closing line's LF has arrived, and stays visible while idle);
  * hand-built boundary cases, real ``P03.py`` CLI runs and a throughput
    metric are reported as observed values.

Only the Python standard library and the local workspace are used.
"""

from __future__ import annotations

import base64
import json
import os
import random
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import P03  # noqa: E402  (published reference; its __main__ block is guarded)
import note_stream as ns  # noqa: E402
from note_stream import NoteStreamDecoder, decode_notes  # noqa: E402

VERBOSE = "--verbose" in sys.argv or os.environ.get("VERIFY_VERBOSE") == "1"

CHECKS_RUN = 0
FAILURES: List[Tuple[str, str]] = []
OBSERVED: Dict[str, object] = {}
PLANS_RUN = 0
BYTES_FED = 0


def check(condition: bool, label: str, detail: str = "") -> bool:
    """Record a check; successful checks are only printed in --verbose mode."""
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


# ---------------------------------------------------------------------------
# Independent oracle: a second, deliberately simple whole-text implementation
# of the statement's grammar.  It shares no code with note_stream or P03's
# lines_to_value.
# ---------------------------------------------------------------------------
_HEADER_RE = re.compile(r"^(.+): ([|>])$")


def oracle_decode(wire: bytes) -> List[Dict[str, object]]:
    text = wire.decode("utf-8")
    split = text.split("\n")
    if not split or split[-1] != "":
        raise AssertionError("oracle expects the wire to end with LF")
    raw_lines = split[:-1]
    # CRLF tolerance: offsets count the raw bytes (CR included); parsing sees
    # the line with a single trailing CR removed.
    lines = [line[:-1] if line.endswith("\r") else line for line in raw_lines]

    line_end_offset: List[int] = []
    pos = 0
    for raw in raw_lines:
        pos += len(raw.encode("utf-8")) + 1  # raw line bytes plus its LF
        line_end_offset.append(pos)

    notes: List[Dict[str, object]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line == ".":
            i += 1
            continue
        header = _HEADER_RE.fullmatch(line)
        if header is None:
            raise AssertionError(f"oracle: malformed header at line {i}: {line!r}")
        name, mode = header.group(1), header.group(2)
        i += 1
        rows: List[str] = []
        while i < len(lines):
            current = lines[i]
            if current.startswith("  "):
                rows.append(current[2:])
                i += 1
            elif current == "." or _HEADER_RE.fullmatch(current):
                break
            else:
                raise AssertionError(f"oracle: malformed body line at {i}: {current!r}")

        body = ""  # folding written independently, explicit branch per gap
        for j, row in enumerate(rows):
            if j:
                if mode == ">" and rows[j - 1] != "" and row != "":
                    body += " "
                else:
                    body += "\n"
            body += row

        terminator_line = lines[i]
        notes.append(
            {
                "name": name,
                "mode": mode,
                "text": body,
                "visible_at": line_end_offset[i],
                "terminator": "period" if terminator_line == "." else "header",
            }
        )
    return notes


def events_to_truth(events: Sequence[list]) -> List[Tuple[int, str, str]]:
    truth = []
    for offset, payload in events:
        kind, name, body = payload
        assert kind == "note", payload
        truth.append((int(offset), name, body))
    return truth


def compare_notes(
    notes: Sequence[ns.Note],
    truth: Sequence[Tuple[int, str, str]],
    oracle: Sequence[Dict[str, object]],
) -> Tuple[bool, str]:
    """Deep-compare decoder notes against P03 events and the oracle."""
    if len(notes) != len(truth):
        return False, f"count {len(notes)} != P03 events {len(truth)}"
    for k, (note, (offset, name, body)) in enumerate(zip(notes, truth)):
        if note.name != name or note.text != body or note.visible_at != offset:
            return (
                False,
                f"note[{k}] decoder=(name={note.name!r}, text={note.text!r}, "
                f"off={note.visible_at}, term={note.terminator!r}) vs "
                f"P03=(name={name!r}, text={body!r}, off={offset})",
            )
        if k < len(oracle):
            o = oracle[k]
            if (
                note.name != o["name"]
                or note.mode != o["mode"]
                or note.text != o["text"]
                or note.visible_at != o["visible_at"]
                or note.terminator != o["terminator"]
            ):
                return False, f"note[{k}] decoder={note!r} vs oracle={o!r}"
    return True, ""


# ---------------------------------------------------------------------------
# Chunk segmentation plans
# ---------------------------------------------------------------------------
def segmentation_plans(wire: bytes, seed: int, exhaustive: bool) -> List[Tuple[str, List[bytes]]]:
    plans: List[Tuple[str, List[bytes]]] = []
    length = len(wire)

    plans.append(("byte-at-a-time", [wire[i : i + 1] for i in range(length)]))
    for width in range(1, 17 if exhaustive else 9):
        plans.append(
            (f"fixed-width-{width}", [wire[i : i + width] for i in range(0, length, width)])
        )

    rng = random.Random(seed)
    random_rounds = 120 if exhaustive else 25
    max_cuts = min(length - 1, 40 if exhaustive else 12)
    for round_idx in range(random_rounds):
        if length <= 2 or max_cuts < 1:
            cuts: List[int] = []
        else:
            cut_count = rng.randrange(1, max_cuts + 1)
            cuts = sorted(rng.sample(range(1, length), cut_count))
        chunks: List[bytes] = []
        start = 0
        for cut in cuts:
            chunks.append(wire[start:cut])
            start = cut
        chunks.append(wire[start:])
        plans.append((f"random-cuts-{round_idx:03d}", chunks))

    if exhaustive:
        for cut in range(1, length):  # two chunks at every byte boundary
            plans.append((f"two-way-cut-{cut}", [wire[:cut], wire[cut:]]))

    line_chunks: List[bytes] = []
    cursor = 0
    while True:
        nl = wire.find(b"\n", cursor)
        if nl < 0:
            line_chunks.append(wire[cursor:])
            break
        line_chunks.append(wire[cursor : nl + 1])
        cursor = nl + 1
    plans.append(("line-aligned", line_chunks))
    plans.append(
        ("line-pairs", [b"".join(line_chunks[i : i + 2]) for i in range(0, len(line_chunks), 2)])
    )
    return plans


def run_plan(chunks: Sequence[bytes]) -> List[ns.Note]:
    decoder = NoteStreamDecoder()
    emitted: List[ns.Note] = []
    for chunk in chunks:
        emitted.extend(decoder.feed(chunk))
    tail = decoder.finish()
    if tail:
        raise AssertionError(f"finish() emitted unexpected {tail!r} for a complete wire")
    if [n.index for n in emitted] != [n.index for n in decoder.notes]:
        raise AssertionError("feed() return stream diverged from the append-only note log")
    return list(decoder.notes)


def check_segmentations(
    wire: bytes, truth: Sequence[Tuple[int, str, str]], seed: int, exhaustive: bool, label: str
) -> int:
    global PLANS_RUN, BYTES_FED
    plans = segmentation_plans(wire, seed, exhaustive)
    failures: List[str] = []
    for plan_name, chunks in plans:
        PLANS_RUN += 1
        BYTES_FED += sum(len(c) for c in chunks)
        try:
            streamed = run_plan(chunks)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"[{plan_name}] raised {type(exc).__name__}: {exc}")
            continue
        ok, detail = compare_notes(streamed, truth, [])  # oracle already compared on whole wire
        if not ok:
            failures.append(f"[{plan_name}] {detail}")
    check(
        not failures,
        f"{label}: {len(plans)} segmentation plans all yield identical notes/offsets",
        "; ".join(failures[:3])[:800],
    )
    if VERBOSE:
        for name, _chunks in plans:
            print(f"    plan {name}: ok")
    return len(plans)


# ---------------------------------------------------------------------------
# Visibility timing at byte granularity
# ---------------------------------------------------------------------------
def check_visibility_timing(
    wire: bytes, truth: Sequence[Tuple[int, str, str]], label: str
) -> None:
    problems: List[str] = []

    for k, (offset, name, _body) in enumerate(truth):
        # (a) Prefix ending exactly at the event offset: note already visible;
        #     an empty "idle" feed must leave the log unchanged.
        decoder = NoteStreamDecoder()
        newly = decoder.feed(wire[:offset])
        if not any(n.visible_at == offset and n.name == name for n in newly):
            problems.append(f"{name}: not returned by feed(wire[:{offset}])")
        if [n.name for n in decoder.notes] != [t[1] for t in truth[: k + 1]]:
            problems.append(
                f"{name}: prefix@{offset} exposed {[n.name for n in decoder.notes]} "
                f"expected {[t[1] for t in truth[: k + 1]]}"
            )
        before = len(decoder.notes)
        if decoder.feed(b"") != [] or len(decoder.notes) != before:
            problems.append(f"{name}: idle empty feed changed visibility")

        # (b) One byte shorter (closing LF not yet arrived): event hidden.
        if offset > 0:
            short = NoteStreamDecoder()
            short.feed(wire[: offset - 1])
            if [n.name for n in short.notes] != [t[1] for t in truth[:k]]:
                problems.append(
                    f"{name}: visible before closing LF: {[n.name for n in short.notes]}"
                )
            if any(n.visible_at == offset for n in short.notes):
                problems.append(f"{name}: claimed offset {offset} before LF arrived")

        # (c) Byte-by-byte arrival: publication must occur on the LF byte.
        stepped = NoteStreamDecoder()
        fired_position = None
        for pos in range(offset):
            newly = stepped.feed(wire[pos : pos + 1])
            if any(n.visible_at == offset for n in newly):
                fired_position = pos + 1
                break
        if fired_position != offset:
            problems.append(f"{name}: byte-stepped fire position {fired_position} != {offset}")

    check(
        not problems,
        f"{label}: visibility timing exact at all {len(truth)} terminators "
        "(prefix boundaries, idle, byte-step)",
        "; ".join(problems[:5])[:1000],
    )


# ---------------------------------------------------------------------------
# Hand-built boundary cases
# ---------------------------------------------------------------------------
def check_handcrafted() -> None:
    section("Hand-built boundary cases")
    cases: List[Tuple[str, bytes, List[Tuple[str, str, str]]]] = [
        ("empty wire", b"", []),
        ("period only (zero notes)", b".\n", []),
        ("raw mode keeps every break incl. empty rows",
         b"a: |\n  \n  x\n  \n  y\n.\n",
         [("a", "|", "\nx\n\ny")]),
        ("fold keeps breaks beside empty rows",
         b"a: >\n  \n  x\n  \n  y\n.\n",
         [("a", ">", "\nx\n\ny")]),
        ("fold keeps row-leading/trailing spaces (three-space wire indent)",
         b"a: >\n  alpha\n   x\n  beta \n.\n",
         [("a", ">", "alpha  x beta ")]),
        ("fold single row inserts no separator",
         b"only: >\n  lone\n.\n",
         [("only", ">", "lone")]),
        ("body content resembling a header stays a body row",
         b"a: >\n  t9: >\n  normal\n.\n",
         [("a", ">", "t9: > normal")]),
        ("body row of two spaces is empty content",
         b"a: |\n  \n.\n",
         [("a", "|", "")]),
        ("unicode content and UTF-8 byte offsets",
         "备注: >\n  你好\n  世界\n.\n".encode("utf-8"),
         [("备注", ">", "你好 世界")]),
        ("CRLF line endings tolerated",
         b"a: >\r\n  x\r\n  y\r\n.\r\n",
         [("a", ">", "x y")]),
        ("two notes separated by next header, last by period",
         b"first: |\n  l1\n  l2\nsecond: >\n  a\n  b\n.\n",
         [("first", "|", "l1\nl2"), ("second", ">", "a b")]),
        ("name with spaces and colon-ish text",
         b"my note 42: |\n  hello\n.\n",
         [("my note 42", "|", "hello")]),
    ]

    problems: List[str] = []
    for label, wire, expected in cases:
        notes = decode_notes(wire)
        got = [(n.name, n.mode, n.text) for n in notes]
        if got != expected:
            problems.append(f"[{label}] one-shot got {got!r} expected {expected!r}")
        byte_split = ns.decode_chunks([wire[i : i + 1] for i in range(len(wire))])
        got_split = [(n.name, n.mode, n.text) for n in byte_split]
        if got_split != expected:
            problems.append(f"[{label}] byte-split got {got_split!r} expected {expected!r}")
        # The independent oracle must agree with the decoder on every field.
        if wire.strip():
            try:
                oracle = oracle_decode(wire)
                for n, o in zip(notes, oracle):
                    if (n.name, n.mode, n.text, n.visible_at, n.terminator) != (
                        o["name"], o["mode"], o["text"], o["visible_at"], o["terminator"]):
                        problems.append(f"[{label}] oracle mismatch: {n!r} vs {o!r}")
                if len(notes) != len(oracle):
                    problems.append(f"[{label}] oracle count {len(oracle)} != {len(notes)}")
            except AssertionError as exc:
                problems.append(f"[{label}] oracle raised {exc}")
    check(not problems, f"{len(cases)} crafted boundary cases (one-shot + byte-split + oracle)",
          "; ".join(problems[:5])[:1200])

    wire = b"a: >\r\n  x\r\n.\r\n"
    notes = decode_notes(wire)
    check(
        bool(notes) and notes[0].visible_at == len(wire),
        "CRLF publication offset counts bytes incl. CR",
        f"off={notes[0].visible_at if notes else None} wire_len={len(wire)}",
    )

    malformed_problems = []
    for bad_label, bad_wire in [
        ("bad header mode", b"a: ?\n  x\n.\n"),
        ("unindented stray line", b"a: |\nnot-a-body-line\n.\n"),
        ("garbage before header", b"junk\n"),
        ("header without mode", b"a:\n  x\n.\n"),
    ]:
        try:
            decode_notes(bad_wire)
        except ns.ProtocolError:
            if VERBOSE:
                print(f"  PASS  malformed rejected: {bad_label}")
        except Exception as exc:  # noqa: BLE001
            malformed_problems.append(f"{bad_label}: {type(exc).__name__}: {exc}")
        else:
            malformed_problems.append(f"{bad_label}: no exception raised")
    check(not malformed_problems, "malformed wires raise ns.ProtocolError",
          "; ".join(malformed_problems))


# ---------------------------------------------------------------------------
# Reference-driven matrix
# ---------------------------------------------------------------------------
def check_reference_matrix() -> None:
    section("Reference matrix against P03.folded_text events")
    seeds = [17, 1, 2, 42, 20261212]
    record_counts = [0, 1, 2, 4, 9]
    total_cases = 0
    total_plans = 0
    started = time.perf_counter()

    for seed in seeds:
        for n_records in record_counts:
            pack = P03.folded_text(random.Random(seed), n_records)
            wire = bytes(pack.data)
            truth = events_to_truth(pack.events)
            label = f"seed={seed} n={n_records} bytes={len(wire)} notes={len(truth)}"
            total_cases += 1
            print(f"  case {label}")

            offsets = [o for o, _, _ in truth]
            timing_shape_ok = (
                offsets == sorted(offsets)
                and len(set(offsets)) == len(offsets)
                and all(o >= 1 and wire[o - 1 : o] == b"\n" for o in offsets)
            )
            check(timing_shape_ok, f"{label}: event offsets strict/increasing/LF-aligned")

            oracle = oracle_decode(wire)
            oracle_ok, oracle_detail = compare_notes(
                decode_notes(wire), truth, oracle
            )
            check(oracle_ok, f"{label}: one-shot bytes == P03 events == independent oracle",
                  oracle_detail)

            str_ok, str_detail = compare_notes(
                decode_notes(wire.decode("utf-8")), truth, oracle
            )
            check(str_ok, f"{label}: one-shot str input identical (UTF-8 byte offsets)",
                  str_detail)

            check_visibility_timing(wire, truth, label)

            exhaustive = (seed == 17 and n_records in (4, 9)) or (seed == 42 and n_records == 9)
            n_plans = check_segmentations(
                wire, truth, seed * 1000 + n_records, exhaustive, label
            )
            total_plans += n_plans

    elapsed = time.perf_counter() - started
    OBSERVED["matrix"] = {
        "generated_cases": total_cases,
        "segmentation_plans": total_plans,
        "plans_run_total": PLANS_RUN,
        "bytes_fed_through_chunk_runners": BYTES_FED,
        "seconds": round(elapsed, 3),
    }
    print(f"  matrix done: {total_cases} cases, {total_plans} plans this run "
          f"({PLANS_RUN} plan executions total), {elapsed:.2f}s")


# ---------------------------------------------------------------------------
# Real CLI runs of the published P03.py
# ---------------------------------------------------------------------------
def check_real_cli() -> None:
    section("Real runs of published P03.py CLI")
    canonical = {
        ("4", "17"): {"bytes": 163, "offsets": [52, 100, 141, 163],
                      "names": ["t0", "t1", "t2", "t3"]},
    }
    cli_observed = []
    for args in [["4", "17"], ["0", "1"], ["10", "7"], ["20", "123"]]:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "P03.py"), *args],
            cwd=str(ROOT), capture_output=True, text=True, timeout=30, check=False,
        )
        if not check(proc.returncode == 0, f"P03.py {' '.join(args)} exits 0",
                     proc.stderr.strip()[-500:]):
            continue
        payload = json.loads(proc.stdout.strip())
        wire = base64.b64decode(payload["wire_base64"])
        truth = events_to_truth(payload["events"])
        ok, detail = compare_notes(decode_notes(wire), truth, oracle_decode(wire))
        check(ok, f"CLI P03.py {' '.join(args)}: decoder reproduces its JSON events", detail)
        obs = {"args": args, "wire_bytes": len(wire),
               "event_offsets": [e[0] for e in payload["events"]],
               "note_names": [e[1][1] for e in payload["events"]]}
        cli_observed.append(obs)
        print(f"     observed {args}: {obs}")

        canon = canonical.get(tuple(args))  # type: ignore[arg-type]
        if canon:
            check(len(wire) == canon["bytes"], "canonical `P03.py 4 17` wire bytes = 163",
                  f"got {len(wire)}")
            check([e[0] for e in payload["events"]] == canon["offsets"],
                  "canonical `P03.py 4 17` event offsets = [52,100,141,163]",
                  f"got {[e[0] for e in payload['events']]}")
            check(obs["note_names"] == canon["names"],
                  "canonical `P03.py 4 17` names = t0..t3")
            OBSERVED["canonical_seed17_n4"] = {
                "wire_base64": payload["wire_base64"],
                "events": payload["events"],
                "decoded_notes": [n.__dict__ for n in decode_notes(wire)],
            }
    OBSERVED["cli_runs"] = cli_observed


# ---------------------------------------------------------------------------
# Scale / runtime observation
# ---------------------------------------------------------------------------
def check_scale() -> None:
    section("Scale and throughput observations")
    pack = P03.folded_text(random.Random(20261212), 500)
    wire = bytes(pack.data)
    truth = events_to_truth(pack.events)

    t0 = time.perf_counter()
    notes = decode_notes(wire)
    one_shot_s = time.perf_counter() - t0
    ok, detail = compare_notes(notes, truth, oracle_decode(wire))
    check(ok and len(notes) == 500, "scale: 500-note one-shot matches events + oracle", detail)

    t0 = time.perf_counter()
    streamed = ns.decode_chunks([wire[i : i + 1] for i in range(len(wire))])
    byte_s = time.perf_counter() - t0
    ok2, detail2 = compare_notes(streamed, truth, [])
    check(ok2, "scale: 500-note byte-at-a-time stream identical", detail2)

    mib = len(wire) / (1024 * 1024)
    OBSERVED["scale_500"] = {
        "wire_bytes": len(wire),
        "one_shot_seconds": round(one_shot_s, 4),
        "byte_at_a_time_seconds": round(byte_s, 4),
        "one_shot_MiB_per_s": round(mib / one_shot_s, 2) if one_shot_s else None,
        "byte_feed_MiB_per_s": round(mib / byte_s, 2) if byte_s else None,
    }
    print(f"     wire={len(wire)} bytes; one-shot {one_shot_s:.4f}s "
          f"({mib / one_shot_s:.1f} MiB/s); byte-at-a-time {byte_s:.4f}s "
          f"({mib / byte_s:.1f} MiB/s)")
    check(one_shot_s < 5.0 and byte_s < 10.0,
          "scale runtimes within generous limits",
          f"one_shot={one_shot_s:.3f}s byte={byte_s:.3f}s")


def check_reference_material() -> None:
    section("Reference material")
    p03 = ROOT / "P03.py"
    check(p03.is_file(), "P03.py reference material is present")
    source = p03.read_text(encoding="utf-8")
    check("def folded_text" in source and "wire_base64" in source,
          "P03.py still provides folded_text generator and wire_base64 CLI")
    OBSERVED["python"] = sys.version.split()[0]
    OBSERVED["executable"] = sys.executable
    OBSERVED["workspace_root"] = str(ROOT)


def main() -> int:
    print("P03 remark-stream verification")
    print(f"python: {sys.executable} ({sys.version.split()[0]}) "
          f"verbose={VERBOSE}")
    started = time.perf_counter()
    try:
        check_reference_material()
        check_handcrafted()
        check_reference_matrix()
        check_real_cli()
        check_scale()
    except Exception:  # noqa: BLE001 - harness crash must still fail loudly
        print("\n!!! verify harness raised an unexpected exception:")
        traceback.print_exc()
        FAILURES.append(("harness-exception", traceback.format_exc()))

    elapsed = time.perf_counter() - started
    OBSERVED["verify_total_seconds"] = round(elapsed, 3)
    OBSERVED["checks_recorded"] = CHECKS_RUN
    OBSERVED["segmentation_plan_executions"] = PLANS_RUN

    section("Observed values")
    print(json.dumps(OBSERVED, ensure_ascii=False, indent=2, default=str))

    section("Result")
    print(f"checks recorded: {CHECKS_RUN}; segmentation plans executed: {PLANS_RUN}; "
          f"failures: {len(FAILURES)}; elapsed {elapsed:.2f}s")
    if FAILURES:
        print("\nVERIFY FAILED:")
        for label, detail in FAILURES:
            print(f"  - {label}: {detail[:400]}")
        return 1
    print("VERIFY OK: every check passed; implementation reproduces P03 event bodies "
          "and visibility offsets under all tested segmentations and boundaries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
