import { test } from "node:test";
import assert from "node:assert/strict";

import { createStudio } from "../src/index.js";
import { cpRange } from "./helpers.mjs";

/**
 * Fixture: source S has ONE quoted span that crosses two differently
 * authorized character segments ("AAAA" -> g1, "BBBB" -> g2).
 */
function buildCrossSegmentStudio() {
  const sText = "开头AAAA-BBBB结尾";
  const a = cpRange(sText, "AAAA");
  const b = cpRange(sText, "BBBB");
  const span = { start: a.start, end: b.end }; // "AAAA-BBBB"
  const rText = "引用：AAAA-BBBB。";
  const q = cpRange(rText, "AAAA-BBBB");

  const studio = createStudio({
    readers: [
      { id: "u1", groups: ["g1"] },
      { id: "u12", groups: ["g1", "g2"] },
      { id: "u0" },
      { id: "audit", roles: ["auditor"] },
    ],
    annotations: [
      {
        id: "S",
        author: "src",
        audience: ["*"],
        text: sText,
        ops: [
          { type: "acl", start: a.start, end: a.end, audience: ["g1"] },
          { type: "acl", start: b.start, end: b.end, audience: ["g2"] },
        ],
      },
      {
        id: "R",
        author: "quoter",
        audience: ["*"],
        text: rText,
        ops: [
          { type: "quote", start: q.start, end: q.end, source: { annotationId: "S", version: 1, start: span.start, end: span.end } },
        ],
      },
    ],
  });
  return { studio, ranges: { a, b, span, q } };
}

test("quote inherits per-character authorization: reader of only g1 sees AAAA but not BBBB", () => {
  const { studio } = buildCrossSegmentStudio();
  const view = studio.render({ annotationId: "R", readerId: "u1" });

  assert.equal(view.accessible, true);
  assert.equal(view.text, "引用：AAAA-████。", "only the BBBB run is replaced one glyph per char");
  assert.ok(!view.text.includes("BBBB"), "restricted chars must never appear");
  assert.equal(view.text.length, Array.from("引用：AAAA-BBBB。").length, "redaction is one glyph per code point (offsets stable)");

  const citation = view.citations[0];
  assert.equal(citation.clickable, false);
  assert.equal(citation.allowed, false);
  assert.deepEqual(citation.redactedRanges, [{ start: 7, end: 11 }], "BBBB in source coordinates");
  assert.deepEqual(citation.visibleRanges, [{ start: 2, end: 7 }], "AAAA plus the unconstrained '-' form one allowed run");
  assert.ok(citation.denialReasons.some((r) => r.kind === "segment-acl" && r.start === 7 && r.end === 11));

  const resolved = studio.resolveCitation("u1", citation);
  assert.equal(resolved.allowed, false);
  assert.ok(resolved.denialReasons.some((r) => r.kind === "segment-acl"));
});

test("reader satisfying every character segment sees the whole quote and a clickable link", () => {
  const { studio } = buildCrossSegmentStudio();
  const view = studio.render({ annotationId: "R", readerId: "u12" });
  assert.equal(view.text, "引用：AAAA-BBBB。");
  assert.equal(view.redacted.length, 0);
  assert.equal(view.citations[0].clickable, true);
  assert.equal(view.citations[0].href, "review-studio://annotations/S/versions/1?chars=2-11");

  const resolved = studio.resolveCitation("u12", view.citations[0]);
  assert.equal(resolved.allowed, true);
  assert.equal(resolved.quotedText, "AAAA-BBBB");
});

test("reader in neither segment has all quoted characters redacted and no link", () => {
  const { studio } = buildCrossSegmentStudio();
  const view = studio.render({ annotationId: "R", readerId: "u0" });
  assert.equal(view.text, "引用：████-████。", "both granted runs hidden; the unconstrained '-' stays");
  assert.ok(!view.text.includes("AAAA"));
  assert.ok(!view.text.includes("BBBB"));
  assert.equal(view.citations[0].clickable, false);
  assert.deepEqual(
    view.citations[0].redactedRanges.map((r) => [r.start, r.end]),
    [[2, 6], [7, 11]],
  );
});

test("same content quoted twice is judged by each respective source, not by text", () => {
  const s1Text = "来源一的机密内容在此";
  const s2Text = "来源二也写了机密两个字";
  const k1 = cpRange(s1Text, "机密");
  const k2 = cpRange(s2Text, "机密");
  const rText = "甲引用：机密；乙引用：机密。";
  const q1 = cpRange(rText, "机密", 0);
  const q2 = cpRange(rText, "机密", 1);

  const studio = createStudio({
    readers: [{ id: "alice" }, { id: "bob" }],
    annotations: [
      {
        id: "S1", author: "a", audience: ["*"], text: s1Text,
        ops: [{ type: "acl", start: k1.start, end: k1.end, audience: ["alice"] }],
      },
      {
        id: "S2", author: "b", audience: ["*"], text: s2Text,
        ops: [{ type: "acl", start: k2.start, end: k2.end, audience: ["bob"] }],
      },
      {
        id: "R", author: "c", audience: ["*"], text: rText,
        ops: [
          { type: "quote", start: q1.start, end: q1.end, source: { annotationId: "S1", version: 1, start: k1.start, end: k1.end } },
          { type: "quote", start: q2.start, end: q2.end, source: { annotationId: "S2", version: 1, start: k2.start, end: k2.end } },
        ],
      },
    ],
  });

  const alice = studio.render({ annotationId: "R", readerId: "alice" });
  assert.equal(alice.citations[0].source.annotationId, "S1");
  assert.equal(alice.citations[0].clickable, true, "alice owns S1's character grant");
  assert.equal(alice.citations[1].source.annotationId, "S2");
  assert.equal(alice.citations[1].clickable, false, "identical text from S2 still denied for alice");
  assert.equal((alice.text.match(/机密/g) ?? []).length, 1, "only S1 occurrence survives");
  assert.ok(alice.text.includes("██"), "S2 occurrence redacted");
  assert.equal(studio.resolveCitation("alice", alice.citations[0]).allowed, true);
  assert.equal(studio.resolveCitation("alice", alice.citations[1]).allowed, false);

  const bob = studio.render({ annotationId: "R", readerId: "bob" });
  assert.equal(bob.citations[0].clickable, false);
  assert.equal(bob.citations[1].clickable, true, "bob's grant is judged against S2 independently");
  assert.equal((bob.text.match(/机密/g) ?? []).length, 1);

  // Re-rendering does not cache or cross-contaminate decisions by content.
  const aliceAgain = studio.render({ annotationId: "R", readerId: "alice" });
  assert.deepEqual(aliceAgain.citations.map((c) => c.clickable), [true, false]);
});

test("unicode code-point offsets keep emoji intact during per-char redaction", () => {
  const sText = "😀机密😎";
  const secret = cpRange(sText, "机密");
  const studio = createStudio({
    readers: [{ id: "nobody" }, { id: "sec", groups: ["sec"] }],
    annotations: [
      {
        id: "S", audience: ["*"], text: sText,
        ops: [{ type: "acl", start: secret.start, end: secret.end, audience: ["sec"] }],
      },
      {
        id: "R", audience: ["*"], text: "转：😀机密😎",
        ops: [
          {
            type: "quote",
            start: cpRange("转：😀机密😎", "😀机密😎").start,
            end: cpRange("转：😀机密😎", "😀机密😎").end,
            source: { annotationId: "S", version: 1, start: 0, end: 4 },
          },
        ],
      },
    ],
  });
  const denied = studio.render({ annotationId: "R", readerId: "nobody" });
  assert.equal(denied.text, "转：😀██😎", "astral characters count as one aligned code point");
  const allowed = studio.render({ annotationId: "R", readerId: "sec" });
  assert.equal(allowed.text, "转：😀机密😎");
  assert.equal(allowed.citations[0].clickable, true);
});

test("quote truth validation rejects copied text that does not match the source", () => {
  assert.throws(
    () =>
      createStudio({
        annotations: [
          { id: "S", text: "源文本ABCD", audience: ["*"] },
          {
            id: "R", text: "目标文本XX", audience: ["*"],
            ops: [{ type: "quote", start: 0, end: 4, source: { annotationId: "S", start: 0, end: 4 } }],
          },
        ],
      }),
    /different text/,
  );
});

test("invalid segment ranges and unknown sources are rejected", () => {
  assert.throws(
    () => createStudio({ annotations: [{ id: "S", text: "abc", audience: ["*"], ops: [{ type: "acl", start: 0, end: 9, audience: ["x"] }] }] }),
    /invalid character range/,
  );
  assert.throws(
    () => createStudio({ annotations: [{ id: "R", text: "abc", audience: ["*"], ops: [{ type: "quote", start: 0, end: 2, source: { annotationId: "ghost", start: 0, end: 2 } }] }] }),
    /quote source annotation not found/,
  );
  assert.throws(
    () => createStudio({ annotations: [{ id: "S", text: "abc", audience: ["*"], ops: [{ type: "bogus", start: 0, end: 1 }] }] }),
    /unknown segment op type/,
  );
});
