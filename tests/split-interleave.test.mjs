import { test } from "node:test";
import assert from "node:assert/strict";

import { createStudio, renderHtml } from "../src/index.js";
import { cpRange } from "./helpers.mjs";

/**
 * N mixes the author's own newly written prefix with a quote of S's
 * alice-only secret. N is published with a BROAD audience on purpose: splitting
 * or republishing must not widen the quoted characters.
 */
function buildSplitScenario() {
  const sText = "源批注：机密码X9";
  const secret = cpRange(sText, "机密码X9");
  const prefix = "我独立新写的结论是同意。";
  const nText = `${prefix}机密码X9`;
  const secretInN = cpRange(nText, "机密码X9");
  assert.equal(secretInN.start, prefix.length);

  const studio = createStudio({
    readers: [{ id: "alice" }, { id: "bob" }, { id: "auditor", roles: ["auditor"] }],
    annotations: [
      {
        id: "S",
        author: "source-author",
        audience: ["*"],
        text: sText,
        ops: [{ type: "acl", start: secret.start, end: secret.end, audience: ["alice"] }],
      },
      {
        id: "N",
        author: "carol",
        audience: ["*"],
        text: nText,
        ops: [
          {
            type: "quote",
            start: secretInN.start,
            end: secretInN.end,
            source: { annotationId: "S", version: 1, start: secret.start, end: secret.end },
          },
        ],
      },
    ],
  });
  return { studio, prefix, nText, secretInN, secret };
}

test("split quoted characters keep source constraints and cannot be widened by the new audience", () => {
  const { studio, prefix, secretInN } = buildSplitScenario();
  const prefixLen = Array.from(prefix).length;

  const pieces = studio.splitAnnotation({
    annotationId: "N",
    pieces: [
      { id: "N-NEW", start: 0, end: prefixLen, audience: ["*"] },
      { id: "N-QUOTE", start: secretInN.start, end: secretInN.end, audience: ["*"] },
    ],
  });
  assert.equal(pieces.length, 2);
  const [newPart, quotePart] = pieces;

  // Lineage and carried, offset-remapped provenance.
  assert.equal(newPart.id, "N-NEW");
  assert.equal(newPart.derivedFrom.annotationId, "N");
  assert.equal(newPart.versions[0].text, prefix);
  assert.deepEqual(newPart.versions[0].ops, []);

  assert.equal(quotePart.id, "N-QUOTE");
  assert.equal(quotePart.versions[0].text, "机密码X9");
  assert.equal(quotePart.versions[0].ops.length, 1);
  const carried = quotePart.versions[0].ops[0];
  assert.equal(carried.type, "quote");
  assert.equal(carried.start, 0);
  assert.equal(carried.end, 5);
  assert.deepEqual(carried.source, { annotationId: "S", version: 1, start: 4, end: 9 });

  // Bob: the split-off independent part is fully visible ...
  const newViewBob = studio.render({ annotationId: "N-NEW", readerId: "bob" });
  assert.equal(newViewBob.accessible, true);
  assert.equal(newViewBob.text, prefix);
  assert.deepEqual(newViewBob.citations, []);

  // ... but the split-off quoted part is still bound to S's alice-only segment,
  // even though N-QUOTE declares audience ["*"].
  const quoteViewBob = studio.render({ annotationId: "N-QUOTE", readerId: "bob" });
  assert.equal(quoteViewBob.accessible, true, "the new annotation itself is public");
  assert.equal(quoteViewBob.text, "█████");
  assert.equal(quoteViewBob.citations[0].clickable, false);
  assert.ok(quoteViewBob.citations[0].denialReasons.some((r) => r.kind === "segment-acl"));
  assert.equal(studio.resolveCitation("bob", quoteViewBob.citations[0]).allowed, false);

  const quoteViewAlice = studio.render({ annotationId: "N-QUOTE", readerId: "alice" });
  assert.equal(quoteViewAlice.text, "机密码X9");
  assert.equal(quoteViewAlice.citations[0].clickable, true);

  // The unsplit original N obeys the same rule (no split needed for protection).
  const nBob = studio.render({ annotationId: "N", readerId: "bob" });
  assert.ok(nBob.text.startsWith(prefix), "new writing survives");
  assert.ok(!nBob.text.includes("机密码X9"), "quoted chars stay protected in place");
  assert.equal(nBob.citations[0].clickable, false);

  // Auditor can still trace the split quote back to S.
  const trail = studio.traceProvenance("auditor", { annotationId: "N-QUOTE", start: 0, end: 5 });
  assert.deepEqual(trail.chain.map((n) => n.annotationId), ["N-QUOTE", "S"]);
  assert.equal(trail.root.text, "机密码X9");
});

test("split rejects overlapping pieces and pieces cutting through segment ops", () => {
  const { studio, secretInN } = buildSplitScenario();
  const prefixLen = Array.from("我独立新写的结论是同意。").length;

  assert.throws(
    () =>
      studio.splitAnnotation({
        annotationId: "N",
        pieces: [
          { start: 0, end: prefixLen + 2, audience: ["*"] },
          { start: prefixLen, end: secretInN.end, audience: ["*"] },
        ],
      }),
    /disjoint/,
  );

  // A piece that starts inside the quote span but does not contain it whole cuts an op.
  assert.throws(
    () =>
      studio.splitAnnotation({
        annotationId: "N",
        pieces: [{ start: secretInN.start + 1, end: secretInN.end, audience: ["*"] }],
      }),
    /cuts through segment op/,
  );

  assert.throws(
    () => studio.splitAnnotation({ annotationId: "N", pieces: [] }),
    /non-empty pieces/,
  );
});

test("interleaved timeline: versions, segment grants/revokes, replies and renders stay consistent", () => {
  const text = "时间线机密TOKEN";
  const token = cpRange(text, "TOKEN");
  const studio = createStudio({
    readers: [{ id: "u1", groups: ["g1"] }, { id: "u2" }, { id: "aud", roles: ["auditor"] }],
    annotations: [
      {
        id: "S",
        text,
        audience: ["*"],
        ops: [{ type: "acl", start: token.start, end: token.end, audience: ["g1"] }],
      },
    ],
  });
  const ref = { annotationId: "S", version: 1, start: token.start, end: token.end };

  // t0: u1 allowed by group segment grant; u2 denied.
  assert.equal(studio.resolveCitation("u1", ref).allowed, true);
  assert.equal(studio.resolveCitation("u2", ref).allowed, false);

  // t1: grant u2 on the exact segment range -> u2 now allowed.
  studio.applyAuthChange({
    type: "grant",
    segment: { annotationId: "S", version: 1, start: token.start, end: token.end },
    subjects: ["u2"],
  });
  assert.equal(studio.resolveCitation("u2", ref).allowed, true);

  // t2: a reply is published and quotes S's token; both see via the segment now.
  const rText = "回复里引用 TOKEN";
  const q = cpRange(rText, "TOKEN");
  studio.publishReply({
    id: "R",
    parentId: "S",
    author: "u2",
    text: rText,
    audience: ["*"],
    ops: [
      { type: "quote", start: q.start, end: q.end, source: { ...ref } },
    ],
  });
  assert.equal(studio.render({ annotationId: "R", readerId: "u2" }).text, rText);
  assert.equal(studio.render({ annotationId: "R", readerId: "u1" }).text, rText);

  // t3: S's whole-annotation scope is narrowed to g1 only (new current policy).
  // The reply R inherits the parent chain intersection at decision time, so u2
  // loses the whole reply; u1 (via g1) keeps it and the segment grant still matches.
  studio.applyAuthChange({ type: "set", annotationId: "S", audience: ["g1"] });
  assert.equal(studio.resolveCitation("u1", ref).allowed, true);
  assert.equal(studio.resolveCitation("u2", ref).allowed, false, "annotation chain now excludes u2");
  const rU2 = studio.render({ annotationId: "R", readerId: "u2" });
  assert.equal(rU2.accessible, false, "reply visibility follows the narrowed parent intersection");
  assert.equal(rU2.text, null);
  assert.deepEqual(rU2.citations, []);
  const rU1 = studio.render({ annotationId: "R", readerId: "u1" });
  assert.equal(rU1.accessible, true);
  assert.equal(rU1.citations[0].clickable, true);
  assert.ok(rU1.text.includes("TOKEN"));

  // t4: revoke g1 from the segment itself -> u1 still passes the annotation chain
  // but loses the quoted characters; the citation locks and text redacts. The
  // auditor retains traceability to S@v1.
  studio.applyAuthChange({
    type: "revoke",
    segment: { annotationId: "S", version: 1, start: token.start, end: token.end },
    subjects: ["g1"],
  });
  assert.equal(studio.resolveCitation("u1", ref).allowed, false);
  const rU1After = studio.render({ annotationId: "R", readerId: "u1" });
  assert.equal(rU1After.accessible, true, "annotation-level chain still admits g1");
  assert.equal(rU1After.citations[0].clickable, false);
  assert.ok(!rU1After.text.includes("TOKEN"));
  assert.ok(rU1After.text.includes("█████"));
  const audTrail = studio.traceProvenance("aud", { annotationId: "R", start: q.start, end: q.end });
  assert.equal(audTrail.root.annotationId, "S");
  assert.equal(audTrail.root.access.allowed, true);

  // The auth ledger records every interleaved change in order.
  assert.deepEqual(
    studio.authLog.map((e) => [e.type, e.target.kind]),
    [
      ["grant", "segment"],
      ["set", "annotation"],
      ["revoke", "segment"],
    ],
  );
});

test("HTML for a locked citation emits no reachable href and marks redaction", () => {
  const { studio, prefix, secretInN } = buildSplitScenario();
  studio.splitAnnotation({
    annotationId: "N",
    pieces: [
      { id: "N-NEW", start: 0, end: Array.from(prefix).length, audience: ["*"] },
      { id: "N-QUOTE", start: secretInN.start, end: secretInN.end, audience: ["*"] },
    ],
  });

  const bobHtml = studio.renderToHtml({ annotationId: "N-QUOTE", readerId: "bob" });
  assert.ok(bobHtml.includes("priv-citation--locked"));
  assert.ok(bobHtml.includes("priv-redacted"));
  assert.ok(!bobHtml.includes('href="review-studio://'), "locked citation must not emit a clickable link");
  assert.ok(!bobHtml.includes("机密码X9"), "secret absent from serialized HTML");

  const aliceHtml = studio.renderToHtml({ annotationId: "N-QUOTE", readerId: "alice" });
  assert.ok(aliceHtml.includes('class="priv-citation"'));
  assert.ok(aliceHtml.includes('href="review-studio://annotations/S/versions/1?chars=4-9"'));
  assert.ok(aliceHtml.includes("机密码X9"));

  // renderHtml accepts a view directly as well.
  const view = studio.render({ annotationId: "N-QUOTE", readerId: "alice" });
  assert.equal(renderHtml(view), aliceHtml);
});
