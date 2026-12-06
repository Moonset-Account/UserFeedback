import { test } from "node:test";
import assert from "node:assert/strict";

import { createStudio, renderHtml, renderAnnotationHtml, PrivacyStudioError } from "../src/index.js";
import { cpRange } from "./helpers.mjs";

test("versioned annotation: reader+version selects text, current policy gates access", () => {
  const studio = createStudio({
    readers: [
      { id: "alice" },
      { id: "bob" },
    ],
    annotations: [
      {
        id: "A",
        author: "editor",
        versions: [
          { version: 1, text: "第一版正文。", audience: ["alice", "bob"] },
          { version: 2, text: "第二版正文，已改写。", audience: ["alice"] },
        ],
      },
    ],
  });

  const v1Alice = studio.render({ annotationId: "A", version: 1, readerId: "alice" });
  assert.equal(v1Alice.accessible, true);
  assert.equal(v1Alice.version, 1);
  assert.equal(v1Alice.text, "第一版正文。");

  // Requesting v1 text is allowed for bob while v1 policy snapshot named him,
  // but ACCESS is decided by the CURRENT policy (latest version narrows to alice).
  const v1Bob = studio.render({ annotationId: "A", version: 1, readerId: "bob" });
  assert.equal(v1Bob.accessible, false);
  assert.equal(v1Bob.text, null);
  assert.equal(v1Bob.citations.length, 0);
  assert.ok(v1Bob.denialReasons.some((r) => r.kind === "chain-audience" && r.annotationId === "A"));

  const v2Bob = studio.render({ annotationId: "A", version: 2, readerId: "bob" });
  assert.equal(v2Bob.accessible, false);

  const v2Alice = studio.render({ annotationId: "A", readerId: "alice" }); // latest = v2
  assert.equal(v2Alice.version, 2);
  assert.equal(v2Alice.text, "第二版正文，已改写。");
});

test("unknown annotation/version throws NOT_FOUND rather than leaking", () => {
  const studio = createStudio({ annotations: [] });
  assert.throws(
    () => studio.render({ annotationId: "nope", readerId: "alice" }),
    (err) => err instanceof PrivacyStudioError && err.code === "NOT_FOUND",
  );
  const a = studio.createAnnotation({ id: "A", text: "x", audience: ["alice"] });
  assert.throws(
    () => studio.render({ annotationId: "A", version: 99, readerId: "alice" }),
    /no version 99/,
  );
  assert.equal(a.id, "A");
});

test("omitted audience is deny-by-default", () => {
  const studio = createStudio({ readers: [{ id: "alice" }] });
  studio.createAnnotation({ id: "A", text: "secret" }); // no audience
  const view = studio.render({ annotationId: "A", readerId: "alice" });
  assert.equal(view.accessible, false);
});

test("renderHtml escapes author markup and exposes citation anchors", () => {
  const secret = cpRange("引用 <script>x</script> 段", "<script>x</script>");
  const studio = createStudio({
    readers: [{ id: "alice" }],
    annotations: [
      { id: "S", author: "src", audience: ["*"], text: "来源 <script>x</script> 内容" },
      {
        id: "R",
        author: "<img src=x onerror=alert(1)>",
        audience: ["*"],
        text: "引用 <script>x</script> 段",
        ops: [
          {
            type: "quote",
            start: secret.start,
            end: secret.end,
            source: {
              annotationId: "S",
              version: 1,
              start: cpRange("来源 <script>x</script> 内容", "<script>x</script>").start,
              end: cpRange("来源 <script>x</script> 内容", "<script>x</script>").end,
            },
          },
        ],
      },
    ],
  });

  const view = studio.render({ annotationId: "R", readerId: "alice" });
  assert.equal(view.accessible, true);
  const html = renderHtml(view);
  assert.ok(!html.includes("<script>x</script>"), "raw script markup must be escaped");
  assert.ok(html.includes("&lt;script&gt;x&lt;/script&gt;"));
  assert.ok(!html.includes("<img src=x onerror=alert(1)>"), "author name must be escaped");
  assert.ok(html.includes("&lt;img src=x onerror=alert(1)&gt;"));
  assert.ok(html.includes('class="priv-citation"'));
  assert.ok(html.includes('href="review-studio://annotations/S/versions/1?chars='));
  assert.ok(html.includes('data-citation-link="R#v1#op0"'));

  const htmlOneCall = renderAnnotationHtml(studio, { annotationId: "R", readerId: "alice" });
  assert.equal(htmlOneCall, html);
  assert.equal(typeof studio.renderToHtml({ annotationId: "R", readerId: "alice" }), "string");
});

test("denied view serializes to a denial fragment with no content", () => {
  const studio = createStudio({
    readers: [{ id: "alice" }, { id: "bob" }],
    annotations: [{ id: "A", text: "secret text", audience: ["alice"] }],
  });
  const view = studio.render({ annotationId: "A", readerId: "bob" });
  const html = renderHtml(view);
  assert.ok(html.includes("priv-annotation--denied"));
  assert.ok(!html.includes("secret text"));
});

test("render view is a stable plain object with citation descriptors", () => {
  const studio = createStudio({
    readers: [{ id: "alice" }],
    annotations: [{ id: "A", text: "hello", audience: ["alice"] }],
  });
  const view = studio.render({ annotationId: "A", readerId: "alice" });
  assert.equal(view.schema, "privacy-annotation-view/1");
  assert.equal(view.text, "hello");
  assert.deepEqual(view.redacted, []);
  assert.deepEqual(view.citations, []);
  assert.equal(view.effectiveAudience.includes("alice"), true);
});
