import { test } from "node:test";
import assert from "node:assert/strict";

import {
  audienceAllows,
  intersectAudiences,
  normalizeAudience,
  principalIds,
} from "../src/acl.js";
import {
  buildCitationHref,
  parseCitationHref,
  normalizeSourceRef,
} from "../src/citation.js";
import {
  charLength,
  escapeHtml,
  mergeRuns,
  sliceChars,
  toChars,
} from "../src/text.js";

test("principalIds includes reader id, groups and roles", () => {
  const p = principalIds({ id: "alice", groups: ["reviewers", "staff"], roles: ["auditor"] });
  assert.deepEqual([...p].sort(), ["alice", "auditor", "reviewers", "staff"]);
  assert.deepEqual([...principalIds(null)], []);
});

test("audience matching supports ids, groups, roles and the wildcard", () => {
  const bob = principalIds({ id: "bob", groups: ["editors"], roles: [] });
  assert.equal(audienceAllows(["bob"], bob), true);
  assert.equal(audienceAllows(["editors"], bob), true);
  assert.equal(audienceAllows(["reviewers"], bob), false);
  assert.equal(audienceAllows(["*"], bob), true);
  assert.equal(audienceAllows([], bob), false, "empty audience is deny-by-default");
  assert.equal(audienceAllows(null, bob), false);
});

test("normalizeAudience deduplicates and sorts; null stays null", () => {
  assert.deepEqual(normalizeAudience(["b", "a", "a", 1]), ["1", "a", "b"]);
  assert.deepEqual(normalizeAudience("alice"), ["alice"]);
  assert.equal(normalizeAudience(null), null);
  assert.deepEqual(normalizeAudience([]), []);
});

test("intersectAudiences computes the crowd intersection and ignores nulls", () => {
  assert.deepEqual(intersectAudiences(["a", "b", "c"], ["b", "c", "d"]), ["b", "c"]);
  assert.deepEqual(intersectAudiences(["a"], null, ["a", "b"]), ["a"]);
  assert.deepEqual(intersectAudiences(["a"], ["b"]), []);
  assert.deepEqual(intersectAudiences(), []);
});

test("character helpers count code points, not UTF-16 units", () => {
  const text = "😀机密😎";
  assert.equal(charLength(text), 4);
  assert.deepEqual(toChars(text), ["😀", "机", "密", "😎"]);
  assert.equal(sliceChars(text, 1, 3), "机密");
  assert.equal(sliceChars("abc", 0, 2), "ab");
});

test("mergeRuns unions overlapping and touching half-open runs", () => {
  assert.deepEqual(mergeRuns([{ start: 0, end: 2 }, { start: 2, end: 4 }, { start: 6, end: 8 }]), [
    { start: 0, end: 4 },
    { start: 6, end: 8 },
  ]);
  assert.deepEqual(mergeRuns([]), []);
});

test("escapeHtml neutralizes markup characters", () => {
  assert.equal(escapeHtml('<script>alert("x")</script>'), "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;");
  assert.equal(escapeHtml("a&b<c>d'e"), "a&amp;b&lt;c&gt;d&#39;e");
});

test("citation href builds and parses a pinned source reference", () => {
  const ref = { annotationId: "S 1", version: 2, start: 3, end: 7 };
  const href = buildCitationHref(ref);
  assert.match(href, /^review-studio:\/\/annotations\/S%201\/versions\/2\?chars=3-7$/);
  const parsed = parseCitationHref(href);
  assert.deepEqual(parsed, { annotationId: "S 1", version: 2, start: 3, end: 7 });

  const whole = buildCitationHref({ annotationId: "A", version: 1 });
  assert.equal(whole, "review-studio://annotations/A/versions/1");
  assert.deepEqual(parseCitationHref(whole), { annotationId: "A", version: 1, start: null, end: null });
});

test("normalizeSourceRef defaults version and validates shape", () => {
  assert.deepEqual(normalizeSourceRef({ annotationId: "A", version: 3, start: 0, end: 2 }), {
    annotationId: "A",
    version: 3,
    start: 0,
    end: 2,
  });
  assert.throws(() => normalizeSourceRef({ annotationId: "A" }), /version/);
  assert.throws(() => normalizeSourceRef(null), /annotationId/);
});
