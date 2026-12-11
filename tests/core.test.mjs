import test from "node:test";
import assert from "node:assert/strict";
import {
  foldLine,
  unfold,
  physicalLines,
  inspectText,
  octets,
  escapeText,
  unescapeText,
  serializeCalendar,
  parseCalendar,
  eventIdentity,
  toPublicEvent,
  toIcsDateTime,
  dateTimeParts,
} from "../public/lib/ics.mjs";
import { createBatchController } from "../public/lib/batch-controller.mjs";
import { BATCH_A, BATCH_B, batchPublicSummary } from "../public/data/batches.mjs";

const SC = serializeCalendar;
const allEvents = [...BATCH_A.events, ...BATCH_B.events];

// --- folding ---------------------------------------------------------------

test("fold: every physical line is <= 75 octets, continuation starts with one space", () => {
  for (const event of allEvents) {
    const text = SC([event]);
    const inspection = inspectText(text);
    assert.deepEqual(inspection.violations, [], `violations for ${event.uid}`);
    for (const line of physicalLines(text)) {
      assert.ok(octets(line) <= 75, `line over budget: ${octets(line)}`);
    }
  }
});

test("fold: mixed CJK / astral emoji / narrow ASCII title stays <= 75 octets", () => {
  const summary = BATCH_B.events[0].summary;
  assert.ok(octets(summary) > 75, "fixture must exceed one physical line");
  const folded = foldLine(`SUMMARY:${escapeText(summary)}`);
  for (const line of physicalLines(folded)) {
    assert.ok(octets(line) <= 75);
  }
  for (const line of physicalLines(folded).slice(1)) {
    assert.ok(line.startsWith(" "));
  }
});

test("fold: a repeated emoji string never splits a surrogate pair", () => {
  const summary = "🙂".repeat(80);
  const folded = foldLine(`SUMMARY:${summary}`);
  for (const line of physicalLines(folded)) {
    assert.ok(octets(line) <= 75);
    // No lone surrogates: encode/decode round-trip must be stable.
    assert.equal(new TextDecoder().decode(new TextEncoder().encode(line)), line);
  }
});

test("fold: exact 75-octet line is not folded", () => {
  const line = "X".repeat(75);
  assert.equal(foldLine(line), line);
  assert.equal(physicalLines(foldLine(line)).length, 1);
});

test("fold: line of 76 octets folds into 75 + 1(space)+1", () => {
  const line = "X".repeat(76);
  const lines = physicalLines(foldLine(line));
  assert.equal(lines.length, 2);
  assert.equal(lines[0].length, 75);
  assert.equal(lines[1], " X");
  assert.equal(unfold(foldLine(line))[0], line);
});

test("fold: long CJK run of 40 chars (120 octets) folds at character boundaries", () => {
  const line = "汉".repeat(40); // 3 octets each
  const lines = physicalLines(foldLine(line));
  for (const l of lines) assert.ok(octets(l) <= 75);
  assert.equal(unfold(foldLine(line)).join(""), line);
  // The first line holds 25 whole characters (75 octets), leaving 15:
  // continuation is one space + 15 x 3 = 46 octets.
  assert.equal(lines[0].length, 25);
  assert.equal(lines[1].length, 1 + 15);
});

test("fold: empty logical line stays as a single empty physical line", () => {
  assert.equal(foldLine(""), "");
  assert.deepEqual(physicalLines(foldLine("")), [""]);
});

test("fold: rejects CR/LF inside a content line (no injection)", () => {
  assert.throws(() => foldLine("SUMMARY:a\rb"), /must not contain CR or LF/);
  assert.throws(() => foldLine("SUMMARY:a\nb"), /must not contain CR or LF/);
});

test("fold: refuses input long enough to blow the octet budget via a giant cluster", () => {
  const zwj = "👨‍👩‍👧‍👦"; // 25 octets per cluster
  const line = "SUMMARY:" + zwj.repeat(10);
  const lines = physicalLines(foldLine(line));
  for (const l of lines) assert.ok(octets(l) <= 75, `over: ${octets(l)}`);
  assert.equal(unfold(foldLine(line))[0], line);
});

// --- escaping / parsing ----------------------------------------------------

test("text escaping is exactly reversible for specials", () => {
  const raw = "a,b;c\\d";
  const folded = foldLine(`SUMMARY:${escapeText(raw)}`);
  const logical = unfold(folded);
  assert.equal(logical[0], `SUMMARY:${escapeText(raw)}`);
  const parsed = parseCalendar(
    ["BEGIN:VCALENDAR", "BEGIN:VEVENT", folded, "END:VEVENT", "END:VCALENDAR"].join("\r\n") +
      "\r\n",
  );
  assert.equal(parsed.events[0].props.SUMMARY.value, raw);
});

test("unfold: continuation without predecessor is rejected", () => {
  assert.throws(() => unfold(" X"), /without a predecessor/);
});

test("inspect: detects a lone LF as a non-CRLF break", () => {
  const report = inspectText("A:1\nB:2\r\n");
  assert.ok(report.violations.some((v) => v.includes("CRLF")));
});

// --- date-times ------------------------------------------------------------

test("cross-day date-times keep their wall clock digits verbatim", () => {
  const start = "2026-12-11T23:30:00+08:00";
  const end = "2026-12-12T02:15:00+08:00";
  const s = toIcsDateTime(start);
  const e = toIcsDateTime(end);
  assert.equal(s.value, "20261211T233000");
  assert.equal(e.value, "20261212T021500");
  // No Date round-trip: local-timezone midnight rollover cannot touch these.
});

test("UTC datetime renders with trailing Z and no TZID", () => {
  assert.deepEqual(dateTimeParts("DTSTAMP", "2026-12-11T08:00:00Z", "Asia/Shanghai"), {
    name: "DTSTAMP",
    tzid: null,
    value: "20261211T080000Z",
  });
});

test("offset datetime without TZID is refused instead of silently shifted", () => {
  assert.throws(() => dateTimeParts("DTSTART", "2026-12-11T23:30:00+08:00", null));
});

test("invalid datetime is rejected", () => {
  assert.throws(() => toIcsDateTime("2026-13-40T99:00:00"), /invalid date-time/);
});

// --- privacy boundary ------------------------------------------------------

test("toPublicEvent drops every non-public key", () => {
  const view = toPublicEvent(BATCH_B.events[0]);
  for (const key of Object.keys(view)) {
    assert.ok(
      ["uid", "dtstamp", "start", "end", "summary", "location", "sequence", "status"].includes(key),
      `unexpected key ${key}`,
    );
  }
  assert.equal("organizerDossier" in view, false);
});

test("toPublicEvent rejects records missing required fields", () => {
  assert.throws(() => toPublicEvent({ uid: "x", start: "a", end: "b" }), /summary/);
});

test("serialised bytes never contain a private marker or dossier line", () => {
  const text = SC(allEvents);
  const forbidden = [
    ...allEvents.map((e) => e.organizerDossier.privateMarker),
    "SUMMARY:内部彩排（非公开）",
    "SUMMARY:场次标题（内部占位，不得外发）",
    "该行只是筹备人手记的一部分",
    "筹备人",
    "联系电话",
  ];
  for (const token of forbidden) {
    assert.equal(text.includes(token), false, `leaked: ${token}`);
  }
});

test("public batch summary seen by /api/batches has no dossier", () => {
  for (const batch of [BATCH_A, BATCH_B]) {
    const pub = batchPublicSummary(batch);
    assert.equal(JSON.stringify(pub).includes("organizerDossier"), false);
    assert.equal(JSON.stringify(pub).includes("privateMarker"), false);
    assert.equal(JSON.stringify(pub).includes("INT-"), false);
  }
});

// --- round trip: exact equality after unfold -------------------------------

test("round trip: uid/start/end/summary are identical to the selected batch", () => {
  for (const batch of [BATCH_A, BATCH_B]) {
    const text = SC(batch.events);
    const { events } = parseCalendar(text);
    assert.equal(events.length, batch.events.length);
    const byUid = new Map(events.map((e) => [e.props.UID.value, e]));
    for (const source of batch.events) {
      const identity = eventIdentity(byUid.get(source.uid));
      assert.equal(identity.uid, source.uid);
      assert.equal(identity.summary, source.summary, `summary mismatch ${source.uid}`);
      const dtstart = dateTimeParts("DTSTART", source.start, "Asia/Shanghai");
      assert.equal(identity.dtstart.value, dtstart.value);
      assert.equal(identity.dtstart.tzid, dtstart.tzid);
      const dtend = dateTimeParts("DTEND", source.end, "Asia/Shanghai");
      assert.equal(identity.dtend.value, dtend.value);
      assert.equal(identity.dtend.tzid, dtend.tzid);
    }
  }
});

// --- race guard ------------------------------------------------------------

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

test("race: a slow older batch response cannot overwrite the newer selection", async () => {
  const gates = new Map();
  const loadBatch = (id) => {
    const gate = deferred();
    gates.set(id, gate);
    return gate.promise;
  };

  const controller = createBatchController({ loadBatch });

  const pA = controller.select("batch-2026-12-05");
  const pB = controller.select("batch-2026-12-11");

  // B answers first, then A (the stale one) arrives late.
  gates.get("batch-2026-12-11").resolve(BATCH_B);
  const bResult = await pB;
  gates.get("batch-2026-12-05").resolve(BATCH_A);
  const aResult = await pA;

  assert.equal(bResult.applied, true);
  assert.equal(aResult.applied, false, "stale response must be discarded");
  assert.equal(controller.snapshot().batch.id, "batch-2026-12-11");
  assert.deepEqual(controller.committedEvents(), BATCH_B.events);
});

test("race: stale response arriving first is still superseded by the newer request", async () => {
  const gates = new Map();
  const controller = createBatchController({
    loadBatch: (id) => {
      const g = deferred();
      gates.set(id, g);
      return g.promise;
    },
  });
  const pA = controller.select("batch-2026-12-05");
  const pB = controller.select("batch-2026-12-11");
  gates.get("batch-2026-12-05").resolve(BATCH_A); // A resolves first but is stale
  await pA;
  assert.equal(controller.snapshot().status, "loading");
  gates.get("batch-2026-12-11").resolve(BATCH_B);
  await pB;
  assert.equal(controller.snapshot().batch.id, "batch-2026-12-11");
});

test("race: an error from a stale request does not clobber the newer batch", async () => {
  const gates = new Map();
  const controller = createBatchController({
    loadBatch: (id) => {
      const g = deferred();
      gates.set(id, g);
      return g.promise;
    },
  });
  const pA = controller.select("batch-2026-12-05");
  const pB = controller.select("batch-2026-12-11");
  gates.get("batch-2026-12-11").resolve(BATCH_B);
  await pB;
  gates.get("batch-2026-12-05").reject(new Error("late failure"));
  await pA;
  assert.equal(controller.snapshot().status, "ready");
  assert.equal(controller.snapshot().batch.id, "batch-2026-12-11");
});

test("race: select of the same id after a commit yields the newer token", async () => {
  const controller = createBatchController({
    loadBatch: async (id) => (id === "batch-2026-12-05" ? BATCH_A : BATCH_B),
  });
  await controller.select("batch-2026-12-05");
  await controller.select("batch-2026-12-11");
  assert.equal(controller.snapshot().batch.id, "batch-2026-12-11");
  assert.equal(controller.committedEvents().length, 2);
});

test("committedEvents throws when no batch is ready", () => {
  const controller = createBatchController({ loadBatch: async () => null });
  assert.throws(() => controller.committedEvents(), /no committed batch/);
});
