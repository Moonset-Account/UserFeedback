# Privacy-aware annotation publishing module

A dependency-free Node.js (**Node.js 24.15.0**, ESM) implementation of a
privacy-aware, versioned annotation / review-comment publishing core. It is
built entirely from synthetic in-memory data: no network access, no real
accounts, no external services, and no third-party dependencies.

## What the module guarantees

The task statement is implemented as the following enforceable rules:

1. **Versioned annotations** — every annotation keeps an ordered history of
   versions (`text` + policy snapshot + character-segment operations). A render
   is produced for a chosen reader **and** a chosen version.
2. **Ordinary replies inherit the crowd intersection** — a reply's effective
   audience is the intersection of its own declared ceiling (if any) and the
   **current** audiences of every node on its reply-parent chain. A reply can
   only narrow visibility; an empty intersection grants nobody.
3. **Quoted segments carry per-character authorization** — a quote span copies
   exact code points from a pinned source version. Every quoted character is
   additionally checked against (a) the source annotation's reply-chain policy
   and (b) every `acl` character-segment policy covering that exact source
   character. Adjacent characters with different grants are evaluated
   independently, so redaction can be partial inside one quote.
4. **Splitting cannot widen quoted characters** — splitting an annotation into
   new annotations carries quote provenance (offset-remapped) back to the
   original source; a new annotation with `audience: ["*"]` does not expose
   characters whose sources restrict them. Independently written ranges may be
   split into their own broadly visible annotations freely.
5. **Old-version links are re-checked against current permissions** — citation
   URLs pin the source annotation **id + version + character range**, but every
   link/render/resolve decision evaluates the live authorization ledger.
   Narrowing an annotation (new version or grant/revoke change) immediately
   locks old-version links for readers who lost access; the immutable old
   version text is still returned to readers who currently qualify.
6. **Auditor traceability** — readers carrying the `auditor` role can traverse
   the full `quote → source → original` provenance chain (including after
   narrowing) and resolve the pinned links; ordinary readers receive structural
   chain nodes with per-node access flags and redacted text at denied nodes.
7. **Same content quoted twice is judged per source** — each quote span is
   evaluated against its own source reference; decisions are never memoized by
   text content. Identical strings from two sources with different grants yield
   different visibility/clickability.

All character offsets are half-open ranges of **Unicode code points**
(`Array.from`), so emoji/astral characters count as one. Redaction replaces each
hidden code point with one `█` glyph, keeping every offset aligned.

## Run

```bash
# Required verification command (Node's built-in test runner, no install):
node --test tests/*.test.mjs

# Or via the package script:
npm test

# Narrative end-to-end demo with synthetic data:
node examples/demo.mjs   # or: npm run demo
```

There is nothing to install: `package.json` has no dependencies and the code
uses only Node built-ins (`node:test`, `node:assert/strict`, global `URL`).

## Public API

Entry point: `src/index.js` (package `main`/`exports["."]`).

```js
import {
  createStudio,          // build a studio from a declarative scenario
  Studio,                // the class (also returned by createStudio)
  renderAnnotation,      // structured per-reader/version view
  renderHtml,            // serialize a view to escaped HTML
  renderAnnotationHtml,  // render + HTML in one call
  buildCitationHref, parseCitationHref, normalizeSourceRef,
  intersectAudiences, audienceAllows, normalizeAudience, principalIds,
  charLength, sliceChars, toChars, escapeHtml, REDACTION_GLYPH,
  PrivacyStudioError,
} from "./src/index.js";
```

`studio.render(...)`, `studio.renderHtml(viewOrOptions)` and
`studio.renderToHtml(options)` are also attached as ergonomic instance methods.

### Declarative input — `createStudio(input)`

```js
const studio = createStudio({
  readers: [
    { id: "alice", groups: ["reviewers", "sec-team"], roles: [] },
    { id: "bob", groups: ["reviewers"] },
    { id: "auditor-1", roles: ["auditor"] },
  ],
  annotations: [
    {
      id: "A1",                 // optional; generated when omitted
      author: "zhang",
      // Single-version shorthand:
      text: "正文，含一段受限字符 K-7781。",
      audience: ["alice", "reviewers"], // principal ids / group / role names; "*" = everyone
      ops: [
        // Per-character authorization constraint on this version:
        { type: "acl", start: 12, end: 18, audience: ["sec-team"] },
        // A copied segment with provenance (text must equal the source slice):
        {
          type: "quote",
          start: 20, end: 26,
          source: { annotationId: "S1", version: 1, start: 4, end: 10 },
        },
      ],
      // Or full version history:
      // versions: [
      //   { version: 1, text: "...", audience: ["*"], ops: [...] },
      //   { version: 2, text: "...", audience: ["alice"], ops: [...] },
      // ],
    },
  ],
  authChanges: [
    // Applied in array order AFTER all annotations/versions exist.
    { type: "revoke", target: { kind: "annotation", annotationId: "A1" }, subjects: ["reviewers"] },
    { type: "grant",  segment: { annotationId: "S1", version: 1, start: 4, end: 10 }, subjects: ["u1"] },
    { type: "set",    annotationId: "A1", audience: ["alice"] },
  ],
});
```

Forward references between annotations are allowed: quote sources are resolved
and truth-checked in a second phase. `audience` omitted on the first version is
**deny-by-default** (`[]`).

### Publishing and mutating

| Method | Purpose |
| --- | --- |
| `studio.addReader({ id, groups, roles })` / `addReaders(list)` | Register reader group/role memberships. An unregistered id still works as a principal name. |
| `studio.createAnnotation(spec)` | Publish a root annotation (`kind: "annotation"`, default) or a low-level reply (`kind: "reply", parentId`). |
| `studio.publishReply({ id?, author, parentId, text, audience?, ops?, parentVersion? })` | Publish an ordinary reply; computes the intersection inheritance automatically. `audience` is an optional narrowing ceiling. |
| `studio.appendVersion(annotationId, { version?, text, audience?, ops? })` | Append a version. Omitted `audience` keeps the live policy; a provided audience becomes the new current policy. |
| `studio.splitAnnotation({ annotationId, version?, pieces: [{ id?, start, end, audience?, author? }] })` | Split disjoint code-point ranges into new annotations; carries quote provenance and acl constraints with remapped offsets. Pieces must not cut through segment ops. Returns the new annotation records. |
| `studio.applyAuthChange(change)` | Apply `grant` / `revoke` / `set` to an `annotation` or an exact `segment` range; appends to `studio.authLog`. |

### Reading and enforcement

```js
const view = studio.render({ annotationId: "R1", version: 1, readerId: "bob" });
```

View shape (schema `privacy-annotation-view/1`):

```js
{
  accessible: true,            // false -> { text: null, redacted: [], citations: [], denialReasons }
  audit: false,                // true for auditor-role readers (full view)
  annotationId, kind, author, parentId, version, readerId,
  effectiveAudience: ["alice", "reviewers"],
  text: "…with ██ for hidden code points…",  // same code-point length as the version
  redacted: [{ start, end, reasons: [{ kind: "segment-acl" | "chain-audience", ... }] }],
  citations: [{
    id, opId, ordinal,
    span: { start, end },                 // range in the rendered (quoting) version
    source: { annotationId, version, start, end }, // pinned source coordinates
    href: "review-studio://annotations/S1/versions/1?chars=4-10",
    clickable: false, allowed: false, audit: false,
    visibleRanges: [{ start, end }],     // source-coordinate allowed runs
    redactedRanges: [{ start, end }],    // source-coordinate denied runs
    denialReasons: [...],
    label: "引用 S1 · v1 · 字符 4–10",
  }],
}
```

Other read methods:

- `studio.renderToHtml({ annotationId, version?, readerId })` — escaped HTML
  fragment: clickable `<a class="priv-citation" href=…>` for authorized
  citations, `<span class="priv-citation--locked">` (no `href`) for denied
  ones, and `<span class="priv-redacted">` around hidden runs; a citation list
  in `<nav class="priv-citation-nav">`.
- `studio.resolveCitation(readerId, ref | citationObject | hrefString)` →
  `{ allowed: true, quotedText, source, href, annotation, version }` or
  `{ allowed: false, code: "ACCESS_DENIED", denialReasons, … }`. This is the
  enforcement point for the "re-check old links now" rule.
- `studio.traceProvenance(readerId, { annotationId, version?, start?, end? })`
  → `{ audit, chain: [node, …], root }` where each node is
  `{ annotationId, author, kind, version, range, cycle, access: { allowed, audit, reasons }, text, furtherSources }`.
  Chain order follows quote edges from the given range to the original.
- `studio.effectiveAudience(annotationId)` — current intersection along the
  reply chain (sorted unique principal names).
- `studio.checkAnnotationAccess(annotationId, readerId)` and
  `studio.evaluateSourceRange(ref, readerId)` — lower-level decision primitives.
- `studio.getAnnotation(id)`, `studio.getVersion(id, version?)`,
  `studio.listAnnotations()`, `studio.authLog`, `studio.readers`.

Errors are `PrivacyStudioError` with `.code` of `NOT_FOUND` or `VALIDATION`
(plus `ACCESS_DENIED` returned as a result object from `resolveCitation`).

### Authorization model summary

- Audience entries are principal names: reader ids, group ids, role ids, or
  `"*"` (everyone). A reader presents `{ own id } ∪ groups ∪ roles`.
- A character is visible only when **all** applicable constraints pass: the
  requested annotation's chain policy (for replies, the intersection of every
  ancestor's live audience) and every covering `acl` segment policy on the
  pinned version, plus — for quote characters — the same evaluation at the
  source coordinates.
- Policy evaluation always uses the **current** state after all ingested and
  applied authorization changes; version `audience` snapshots are historical
  records, not the access basis for links.
- The sole bypass is the mandated `auditor` role for audit traversal/reading.

## Layout

```
package.json            # ESM package, test/demo scripts, zero dependencies
src/acl.js              # principal sets, audience matching, intersection
src/text.js             # code-point ranges, redaction, HTML escaping
src/citation.js         # canonical review-studio:// href build/parse
src/errors.js           # PrivacyStudioError / access-denied result
src/studio.js           # Studio: versioned store, ops, ledger, split, access, trace
src/render.js           # per-reader/version structured view + safe HTML
src/index.js            # public exports + studio.render* wiring
tests/helpers.mjs       # synthetic fixture helpers (cpRange, chain fixture)
tests/*.test.mjs        # 6 test files, 39 assertions-grouped tests
examples/demo.mjs       # runnable narrative scenario
```

## Verification scope and evidence

All verification is local, offline, and synthetic. The suite uses only
`node:test` + `node:assert/strict` and hand-written inline fixtures (Chinese
review text, code-point offsets, fake reader/group/role ids); it does not touch
real accounts, documents, or network endpoints, and contains no attack or
bypass payloads — only the defensive permission decisions the task requires.

Commands actually executed in this workspace with Node `v24.15.0`:

```text
$ node --test tests/*.test.mjs
ℹ tests 39
ℹ pass 39
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
```

```text
$ node examples/demo.mjs   # exit 0; transcript exercised all six scenario stages
```

Coverage by test file (39 tests total):

| File | Tests | Spec clauses exercised |
| --- | --- | --- |
| `tests/acl-text-citation.test.mjs` | 9 | principal/group/role/`*` matching, empty-deny, intersection, code-point slicing, run merging, HTML escaping, citation href round-trip |
| `tests/versioned-render.test.mjs` | 6 | reader×version rendering, current policy gating of old versions, NOT_FOUND, default-deny, HTML escaping of markup/author names, denied HTML, view schema |
| `tests/reply-intersection.test.mjs` | 7 | reply inherits parent crowd; declared ceiling intersected; chain propagation; empty intersection; post-narrowing re-narrowing via auth change and via new version; publish validation |
| `tests/quotes-character-auth.test.mjs` | 7 | per-character segment grants with partial redaction inside one quote; all-grants clickable; no-grant redaction; same content quoted twice against S1/S2; Unicode/emoji offsets; quote text-truth and range/source validation |
| `tests/links-auditor.test.mjs` | 6 | old v1 link re-checked after v2 narrowing; revoke/grant ledger live recheck; segment grant/revoke recheck; 3-hop R→S→O auditor trace after hard narrowing; ordinary-reader chain flags; auditor role without registration |
| `tests/split-interleave.test.mjs` | 4 | split independent part vs quoted part (no widening), carried remapped provenance, split validation; interleaved grant/revoke/set/reply/render timeline with transition assertions; locked-vs-clickable HTML |

The demo transcript (`node examples/demo.mjs`) additionally demonstrates, in one
scenario: before-narrowing link decisions per reader, reply intersection,
per-character quote redaction, post-narrowing old-link recheck with distinct
denial reasons, split output for `SPLIT-NEW`/`SPLIT-QUOTE` for bob and alice,
and the auditor provenance hops.

### Known design decisions (where the prompt leaves representation free)

- The public API is defined by this implementation because the workspace
  contained no prior scaffold or prescribed interface; `tests/` is the
  executable specification of the documented API.
- Access decisions (including reply visibility) are evaluated against current
  authorization state at render/resolve time; this applies the prompt's
  "按此刻权限复核" principle consistently to reply chains as well as links.
- Auditors receive full content and traversal via the explicit `auditor` role;
  this is the only privilege bypass and exists solely for the mandated audit
  traceability.
