/**
 * Runnable end-to-end narrative demo (synthetic data only, no network).
 *
 * Run:  node examples/demo.mjs   (or: npm run demo)
 *
 * It walks the whole privacy model from the task statement:
 *   1. versioned annotation with a character-level grant;
 *   2. ordinary reply inheriting the crowd intersection;
 *   3. a segment quote bound to each source character's authorization;
 *   4. narrowing of the original annotation + current-permission re-check of an
 *      old-version link;
 *   5. splitting independent writing into a new annotation without widening
 *      quoted characters;
 *   6. auditor provenance tracing to the original version.
 */

import { createStudio } from "../src/index.js";
import { cpRange } from "../tests/helpers.mjs";

const line = (label, value) => console.log(`  ${label}: ${value}`);
const section = (title) => console.log(`\n=== ${title} ===`);

const studio = createStudio({
  readers: [
    { id: "alice", groups: ["reviewers", "sec-team"] },
    { id: "bob", groups: ["reviewers"] },
    { id: "carol", groups: [] },
    { id: "auditor-1", roles: ["auditor"] },
  ],
  annotations: [
    {
      id: "DRAFT-ANNOTATION-1",
      author: "reviewer-zhang",
      // v1 is broadly visible; the secret run inside it has its own grant.
      versions: [
        {
          version: 1,
          text: "第三章数据口径：公开值 42；密钥轮换码 K-7781 仅限安全组。",
          audience: ["*"],
          ops: [
            {
              type: "acl",
              start: cpRange("第三章数据口径：公开值 42；密钥轮换码 K-7781 仅限安全组。", "K-7781").start,
              end: cpRange("第三章数据口径：公开值 42；密钥轮换码 K-7781 仅限安全组。", "K-7781").end,
              audience: ["sec-team"],
            },
          ],
        },
      ],
    },
  ],
});

const SOURCE = "DRAFT-ANNOTATION-1";
const secretRange = cpRange(
  "第三章数据口径：公开值 42；密钥轮换码 K-7781 仅限安全组。",
  "K-7781",
);
const oldLink = `review-studio://annotations/${SOURCE}/versions/1?chars=${secretRange.start}-${secretRange.end}`;

section("1. Old-version citation link BEFORE narrowing");
for (const reader of ["alice", "bob", "carol", "auditor-1"]) {
  const resolved = studio.resolveCitation(reader, oldLink);
  line(reader, resolved.allowed ? `允许打开，引用文字="${resolved.quotedText}"` : `拒绝（${resolved.denialReasons.map((r) => r.kind).join(",")}）`);
}

section("2. Ordinary reply inherits the parent crowd intersection");
const reply = studio.publishReply({
  id: "REPLY-1",
  parentId: SOURCE,
  author: "bob",
  text: "同意第三章口径，建议补充复核记录。",
});
line("reply effective audience", JSON.stringify(studio.effectiveAudience("REPLY-1")));
for (const reader of ["alice", "bob", "carol"]) {
  const view = studio.render({ annotationId: "REPLY-1", readerId: reader });
  line(reader, view.accessible ? `可见：${view.text}` : "不可见（当前交集不含该读者）");
}

section("3. A segment quote is constrained by each source character grant");
const quoteText = "我引用密钥轮换码 K-7781 做核对。";
const quoteTarget = cpRange(quoteText, "K-7781");
studio.createAnnotation({
  id: "QUOTE-1",
  author: "carol",
  audience: ["*"], // carol publishes broadly, but source chars keep their own grants
  text: quoteText,
  ops: [
    {
      type: "quote",
      start: quoteTarget.start,
      end: quoteTarget.end,
      source: { annotationId: SOURCE, version: 1, start: secretRange.start, end: secretRange.end },
    },
  ],
});
for (const reader of ["alice", "bob", "carol", "auditor-1"]) {
  const view = studio.render({ annotationId: "QUOTE-1", readerId: reader });
  const cite = view.citations[0];
  line(
    reader,
    `text="${view.text}" | citation clickable=${cite.clickable}` +
      (cite.denialReasons.length ? ` | reasons=${cite.denialReasons.map((r) => r.kind).join(",")}` : ""),
  );
}

section("4. Original annotation narrows: v2 audience is alice only");
studio.appendVersion(SOURCE, {
  version: 2,
  text: "第三章数据口径：公开值 42（密钥轮换信息已移出本批注）。",
  audience: ["alice"],
});
line("current audience of source", JSON.stringify(studio.effectiveAudience(SOURCE)));
for (const reader of ["alice", "bob", "carol", "auditor-1"]) {
  const resolved = studio.resolveCitation(reader, oldLink);
  line(
    `${reader} -> old v1 link`,
    resolved.allowed
      ? `仍可打开旧版本，引用="${resolved.quotedText}"（当前版本 v${resolved.annotation.currentVersion}）`
      : `按此刻权限复核拒绝：${resolved.denialReasons.map((r) => `${r.kind}@${r.annotationId ?? r.opId ?? ""}`).join("; ")}`,
  );
}
const bobQuoteAfter = studio.render({ annotationId: "QUOTE-1", readerId: "bob" });
line("bob renders QUOTE-1 after narrowing", `text="${bobQuoteAfter.text}", link clickable=${bobQuoteAfter.citations[0].clickable}`);

section("5. Split independent writing into a new annotation; quotes keep source constraints");
const mixed = "这是我独立新写的复核结论：口径无误。另引：K-7781";
const mixedSecret = cpRange(mixed, "K-7781");
studio.createAnnotation({
  id: "MIXED-1",
  author: "carol",
  audience: ["*"],
  text: mixed,
  ops: [
    {
      type: "quote",
      start: mixedSecret.start,
      end: mixedSecret.end,
      source: { annotationId: SOURCE, version: 1, start: secretRange.start, end: secretRange.end },
    },
  ],
});
const prefixLen = Array.from("这是我独立新写的复核结论：口径无误。另引：").length;
const [independent, quotedPiece] = studio.splitAnnotation({
  annotationId: "MIXED-1",
  pieces: [
    { id: "SPLIT-NEW", start: 0, end: prefixLen, audience: ["*"] },
    { id: "SPLIT-QUOTE", start: mixedSecret.start, end: mixedSecret.end, audience: ["*"] },
  ],
});
line("split pieces", `${independent.id} ("${independent.versions[0].text}") + ${quotedPiece.id} ("${quotedPiece.versions[0].text}")`);
for (const reader of ["bob", "alice"]) {
  const newView = studio.render({ annotationId: "SPLIT-NEW", readerId: reader });
  const qView = studio.render({ annotationId: "SPLIT-QUOTE", readerId: reader });
  line(reader, `SPLIT-NEW="${newView.text}" | SPLIT-QUOTE text="${qView.text}" clickable=${qView.citations[0].clickable}`);
}

section("6. Auditor traces provenance to the original version after narrowing");
const trail = studio.traceProvenance("auditor-1", {
  annotationId: "QUOTE-1",
  version: 1,
  start: quoteTarget.start,
  end: quoteTarget.end,
});
for (const node of trail.chain) {
  console.log(
    `  hop ${node.annotationId}@v${node.version} range=${node.range.start}-${node.range.end} ` +
      `access=${node.access.allowed} text=${JSON.stringify(node.text)} -> ${node.furtherSources.join(", ") || "(original)"}`,
  );
}

section("Demo complete: all checks use in-memory synthetic data and enforced assertions in tests/");
