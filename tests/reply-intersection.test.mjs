import { test } from "node:test";
import assert from "node:assert/strict";

import { createStudio } from "../src/index.js";

function buildThread() {
  const studio = createStudio({
    readers: [
      { id: "alice", groups: ["reviewers"] },
      { id: "bob" },
      { id: "carol" },
      { id: "dave", groups: ["reviewers"] },
    ],
    annotations: [
      { id: "A", author: "root-author", text: "原批注正文", audience: ["alice", "bob", "reviewers"] },
    ],
  });

  const r1 = studio.publishReply({ id: "R1", author: "bob", parentId: "A", text: "普通回复一" });
  const r2 = studio.publishReply({
    id: "R2",
    author: "alice",
    parentId: "R1",
    text: "带收窄声明的回复",
    audience: ["bob", "carol"], // ceiling intersects parent crowd
  });
  const r3 = studio.publishReply({ id: "R3", author: "bob", parentId: "R2", text: "链式回复三" });
  const r4 = studio.publishReply({
    id: "R4",
    author: "carol",
    parentId: "A",
    text: "交集为空的回复",
    audience: ["carol"], // carol is not in A's crowd at all
  });
  return { studio, r1, r2, r3, r4 };
}

test("ordinary reply inherits the parent visible crowd (intersection at publish)", () => {
  const { studio, r1 } = buildThread();
  assert.equal(r1.kind, "reply");
  assert.equal(r1.parentId, "A");
  assert.deepEqual(studio.effectiveAudience("R1"), ["alice", "bob", "reviewers"]);

  assert.equal(studio.render({ annotationId: "R1", readerId: "alice" }).accessible, true);
  assert.equal(studio.render({ annotationId: "R1", readerId: "bob" }).accessible, true);
  assert.equal(studio.render({ annotationId: "R1", readerId: "dave" }).accessible, true, "group principal matches");
  assert.equal(studio.render({ annotationId: "R1", readerId: "carol" }).accessible, false);

  const carolView = studio.render({ annotationId: "R1", readerId: "carol" });
  assert.equal(carolView.text, null);
  assert.ok(carolView.denialReasons.some((r) => r.annotationId === "A" || r.annotationId === "R1"));
});

test("reply declared audience is intersected with the inherited crowd and can only narrow", () => {
  const { studio } = buildThread();
  // R2 asked for {bob, carol}; parent chain allows {alice,bob,reviewers} → {bob}.
  assert.deepEqual(studio.effectiveAudience("R2"), ["bob"]);
  assert.equal(studio.render({ annotationId: "R2", readerId: "bob" }).accessible, true);
  assert.equal(studio.render({ annotationId: "R2", readerId: "alice" }).accessible, false);
  assert.equal(studio.render({ annotationId: "R2", readerId: "carol" }).accessible, false);
  assert.equal(studio.render({ annotationId: "R2", readerId: "dave" }).accessible, false);
});

test("intersection propagates down a reply chain", () => {
  const { studio } = buildThread();
  assert.deepEqual(studio.effectiveAudience("R3"), ["bob"]);
  assert.equal(studio.render({ annotationId: "R3", readerId: "bob" }).accessible, true);
  assert.equal(studio.render({ annotationId: "R3", readerId: "alice" }).accessible, false);
});

test("empty intersection grants nobody (deny-by-default)", () => {
  const { studio } = buildThread();
  assert.deepEqual(studio.effectiveAudience("R4"), []);
  for (const reader of ["alice", "bob", "carol", "dave"]) {
    assert.equal(studio.render({ annotationId: "R4", readerId: reader }).accessible, false, `${reader} must not see R4`);
  }
});

test("later narrowing of the original annotation re-narrows reply visibility at decision time", () => {
  const { studio } = buildThread();
  // Authorization change removes the "reviewers" principal from A's current policy.
  studio.applyAuthChange({ type: "revoke", annotationId: "A", subjects: ["reviewers"] });

  assert.deepEqual(studio.effectiveAudience("A"), ["alice", "bob"]);
  assert.deepEqual(studio.effectiveAudience("R1"), ["alice", "bob"]);
  // R2's own declared ceiling {bob,carol} plus chain → still exactly bob.
  assert.deepEqual(studio.effectiveAudience("R2"), ["bob"]);

  // Dave reached A through the reviewers group and loses access to the whole thread.
  assert.equal(studio.render({ annotationId: "A", readerId: "dave" }).accessible, false);
  assert.equal(studio.render({ annotationId: "R1", readerId: "dave" }).accessible, false);
  // Alice still sees A and R1 by explicit id.
  assert.equal(studio.render({ annotationId: "R1", readerId: "alice" }).accessible, true);
  // R3 remains bob-only because R2 itself was narrowed at publish.
  assert.equal(studio.render({ annotationId: "R3", readerId: "bob" }).accessible, true);
  assert.equal(studio.render({ annotationId: "R3", readerId: "alice" }).accessible, false);
});

test("narrowing via a new annotation version also constrains old replies", () => {
  const studio = createStudio({
    readers: [{ id: "alice" }, { id: "bob" }],
    annotations: [
      { id: "B", text: "父批注 v1", audience: ["*"] },
      { id: "RB", kind: "reply", parentId: "B", text: "回复", audience: ["*"] },
    ],
  });
  assert.equal(studio.render({ annotationId: "RB", readerId: "bob" }).accessible, true);

  studio.appendVersion("B", { version: 2, text: "父批注 v2 缩小", audience: ["alice"] });
  assert.equal(studio.render({ annotationId: "B", version: 1, readerId: "bob" }).accessible, false);
  assert.equal(studio.render({ annotationId: "RB", readerId: "bob" }).accessible, false, "reply follows current parent narrowing");
  assert.equal(studio.render({ annotationId: "RB", readerId: "alice" }).accessible, true);
});

test("publishReply validates its parent and never stores an audience wider than parent", () => {
  const studio = createStudio({ readers: [{ id: "alice" }] });
  assert.throws(() => studio.publishReply({ text: "orphan" }), /parentId/);
  assert.throws(() => studio.publishReply({ parentId: "ghost", text: "x" }), /not found/);

  studio.createAnnotation({ id: "P", text: "p", audience: ["alice"] });
  const reply = studio.publishReply({ id: "RP", parentId: "P", text: "r", audience: ["alice", "bob", "carol"] });
  assert.deepEqual(reply.versions[0].audience, ["alice"], "declared wide audience is intersected away");
});
