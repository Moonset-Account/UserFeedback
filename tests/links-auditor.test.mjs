import { test } from "node:test";
import assert from "node:assert/strict";

import { createStudio } from "../src/index.js";
import { buildChainFixture, cpRange } from "./helpers.mjs";

test("old-version citation links are re-checked against CURRENT permissions after narrowing", () => {
  const sV1 = "旧版正文：可被引用的旧段落";
  const oldRange = cpRange(sV1, "可被引用的旧段落");
  const rText = "回复引用旧段：可被引用的旧段落";
  const qRange = cpRange(rText, "可被引用的旧段落");

  const studio = createStudio({
    readers: [{ id: "alice" }, { id: "bob" }],
    annotations: [
      {
        id: "S",
        author: "author",
        versions: [
          { version: 1, text: sV1, audience: ["*"] },
          { version: 2, text: "新版正文：范围已缩小", audience: ["alice"] },
        ],
      },
      {
        id: "R",
        author: "replyer",
        audience: ["*"],
        text: rText,
        ops: [
          {
            type: "quote",
            start: qRange.start,
            end: qRange.end,
            source: { annotationId: "S", version: 1, start: oldRange.start, end: oldRange.end },
          },
        ],
      },
    ],
  });

  const href = `review-studio://annotations/S/versions/1?chars=${oldRange.start}-${oldRange.end}`;

  // The link still points at the OLD version (pinned), and the version record
  // itself is immutable and retrievable for someone authorised now.
  const aliceLink = studio.resolveCitation("alice", href);
  assert.equal(aliceLink.allowed, true);
  assert.equal(aliceLink.source.version, 1);
  assert.equal(aliceLink.quotedText, "可被引用的旧段落");
  assert.equal(aliceLink.annotation.currentVersion, 2, "current version is v2 even though link pins v1");

  // Bob had access under v1's wide policy; the current policy narrowed to alice.
  const bobLink = studio.resolveCitation("bob", href);
  assert.equal(bobLink.allowed, false);
  assert.equal(bobLink.code, "ACCESS_DENIED");
  assert.ok(bobLink.denialReasons.some((r) => r.kind === "chain-audience" && r.annotationId === "S"));
  assert.equal(bobLink.quotedText, undefined, "denied resolution never returns content");

  // Rendering the containing reply reflects the same current re-check.
  const bobView = studio.render({ annotationId: "R", readerId: "bob" });
  assert.equal(bobView.citations[0].clickable, false);
  assert.ok(!bobView.text.includes("可被引用的旧段落"));
  const aliceView = studio.render({ annotationId: "R", readerId: "alice" });
  assert.equal(aliceView.citations[0].clickable, true);
  assert.ok(aliceView.text.includes("可被引用的旧段落"));
});

test("authorization-change revoke/grant on an annotation rechecks pinned old links live", () => {
  const text = "受控批注内容";
  const range = cpRange(text, "受控批注");
  const studio = createStudio({
    readers: [{ id: "alice" }, { id: "bob" }],
    annotations: [{ id: "T", text, audience: ["alice", "bob"] }],
  });
  const ref = { annotationId: "T", version: 1, start: range.start, end: range.end };

  assert.equal(studio.resolveCitation("bob", ref).allowed, true);

  studio.applyAuthChange({ type: "revoke", annotationId: "T", subjects: ["bob"], note: "scope narrowed" });
  assert.deepEqual(studio.authLog.at(-1).type, "revoke");
  assert.equal(studio.resolveCitation("bob", ref).allowed, false);
  assert.equal(studio.resolveCitation("alice", ref).allowed, true);

  studio.applyAuthChange({ type: "grant", annotationId: "T", subjects: ["bob"] });
  assert.equal(studio.resolveCitation("bob", ref).allowed, true, "re-grant restores current access");
});

test("segment authorization changes also recheck old pinned character ranges", () => {
  const text = "公共前缀 SECRET-PART 公共后缀";
  const secret = cpRange(text, "SECRET-PART");
  const studio = createStudio({
    readers: [{ id: "u1" }, { id: "u2" }],
    annotations: [
      {
        id: "S", audience: ["*"], text,
        ops: [{ type: "acl", start: secret.start, end: secret.end, audience: ["sec"] }],
      },
    ],
    authChanges: [{ type: "grant", segment: { annotationId: "S", version: 1, start: secret.start, end: secret.end }, subjects: ["u1"] }],
  });
  const ref = { annotationId: "S", version: 1, start: secret.start, end: secret.end };
  assert.equal(studio.resolveCitation("u1", ref).allowed, true, "ledger grant to u1");
  assert.equal(studio.resolveCitation("u2", ref).allowed, false);

  studio.applyAuthChange({ type: "revoke", segment: { annotationId: "S", version: 1, start: secret.start, end: secret.end }, subjects: ["u1"] });
  assert.equal(studio.resolveCitation("u1", ref).allowed, false, "revoke takes effect on the old pinned range now");
});

test("auditor follows the full source chain to the original version after narrowing", () => {
  const { studio, ranges } = buildChainFixture({
    authChanges: [
      { type: "set", annotationId: "O", audience: ["alice"] }, // original narrows hard
      { type: "revoke", annotationId: "S", subjects: ["*"] }, // middle loses wildcard
    ],
  });

  const trail = studio.traceProvenance("auditor-1", {
    annotationId: "R",
    version: 1,
    start: ranges.rSecret.start,
    end: ranges.rSecret.end,
  });

  assert.equal(trail.audit, true);
  assert.equal(trail.chain.length, 3, "R -> S -> O");
  assert.deepEqual(
    trail.chain.map((n) => n.annotationId),
    ["R", "S", "O"],
  );
  assert.equal(trail.root.annotationId, "O");
  assert.equal(trail.root.version, 1, "chain reaches the ORIGINAL pinned version");
  assert.deepEqual(trail.root.range, { start: ranges.oSecret.start, end: ranges.oSecret.end });
  assert.ok(trail.chain.every((n) => n.access.allowed), "auditor bypasses current narrowing for traceability");
  assert.equal(trail.root.text, "ROOT-SECRET", "auditor can read the original at the chain end");
  assert.deepEqual(trail.chain[0].furtherSources, [`S@v1:${ranges.sSecret.start}-${ranges.sSecret.end}`]);
  assert.deepEqual(trail.chain[1].furtherSources, [`O@v1:${ranges.oSecret.start}-${ranges.oSecret.end}`]);
  assert.deepEqual(trail.root.furtherSources, [], "O is the original (no further quote)");

  // The auditor's rendered view is full and every citation is clickable.
  const view = studio.render({ annotationId: "R", readerId: "auditor-1" });
  assert.equal(view.audit, true);
  assert.equal(view.text, "顶层批注引用：ROOT-SECRET");
  assert.equal(view.citations[0].clickable, true);
  const resolved = studio.resolveCitation("auditor-1", view.citations[0]);
  assert.equal(resolved.allowed, true);
  assert.equal(resolved.quotedText, "ROOT-SECRET");
});

test("ordinary reader gets structural chain but access flags and redacted text at denied nodes", () => {
  const { studio, ranges } = buildChainFixture({
    authChanges: [{ type: "set", annotationId: "O", audience: ["alice"] }],
  });

  const trail = studio.traceProvenance("bob", {
    annotationId: "R",
    version: 1,
    start: ranges.rSecret.start,
    end: ranges.rSecret.end,
  });
  assert.equal(trail.chain.length, 3, "structure is still traversable for orientation");
  const [rNode, sNode, oNode] = trail.chain;
  assert.equal(rNode.access.allowed, true, "R is public");
  assert.equal(sNode.access.allowed, true, "S is still public at annotation level (its chars are not separately acl-tagged)");
  assert.equal(oNode.access.allowed, false, "O narrowed to alice by current auth change");
  assert.equal(oNode.text, null);
  assert.ok(oNode.access.reasons.some((r) => r.kind === "chain-audience" && r.annotationId === "O"));
});

test("auditor role is recognised through role membership even without reader registration", () => {
  const studio = createStudio({
    readers: [{ id: "admin", roles: ["auditor"] }],
    annotations: [{ id: "A", text: "x", audience: ["nobody"] }],
  });
  const view = studio.render({ annotationId: "A", readerId: "admin" });
  assert.equal(view.accessible, true);
  assert.equal(view.audit, true);
});
