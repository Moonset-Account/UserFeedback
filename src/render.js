/**
 * Reader/version rendering.
 *
 * `renderAnnotation(studio, { annotationId, version, readerId })` returns a
 * structured view:
 *   - `accessible: false` + no text when the reader fails the current chain
 *     authorization for the requested annotation;
 *   - otherwise `text` with every unauthorized code point replaced one-for-one by
 *     a redaction glyph (offsets stay aligned with the original version);
 *   - `redacted` runs in target coordinates with denial reasons;
 *   - `citations`: one descriptor per quote segment, each with its pinned
 *     source ref, canonical href and a CURRENT-permission `clickable` flag plus
 *     per-run visibility inside the quoted source range.
 *
 * `renderHtml(view)` serializes the structured view into escaped HTML with
 * anchor tags for clickable citations and locked markers for denied ones.
 */

import { isAuditor } from "./acl.js";
import { buildCitationHref } from "./citation.js";
import {
  escapeHtml,
  escapeHtmlAttribute,
  mergeRuns,
  toChars,
} from "./text.js";

function dedupeReasons(reasons) {
  const seen = new Set();
  const out = [];
  for (const reason of reasons) {
    const key = JSON.stringify(reason);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(reason);
    }
  }
  return out;
}

/**
 * Render one annotation version for one reader under the current authorization
 * state.
 */
export function renderAnnotation(studio, options = {}) {
  const { annotationId, readerId } = options;
  if (annotationId == null) throw new TypeError("renderAnnotation requires annotationId");
  if (readerId == null) throw new TypeError("renderAnnotation requires readerId");

  const ann = studio.getAnnotation(annotationId);
  const version = studio.getVersion(annotationId, options.version ?? null);
  const reader = studio.getReader(readerId);
  const audit = isAuditor(reader);

  const gate = studio.checkAnnotationAccess(ann.id, readerId);
  if (!gate.allowed) {
    return {
      schema: "privacy-annotation-view/1",
      ok: true,
      accessible: false,
      audit: false,
      annotationId: ann.id,
      kind: ann.kind,
      version: version.version,
      readerId: reader.id,
      effectiveAudience: studio.effectiveAudience(ann.id),
      denialReasons: gate.reasons,
      text: null,
      redacted: [],
      citations: [],
    };
  }

  const originalChars = toChars(version.text);
  /** @type {Map<number, object[]>} target code-point index -> denial reasons */
  const hiddenAt = new Map();
  const hide = (index, reasons) => {
    if (!hiddenAt.has(index)) hiddenAt.set(index, []);
    const bucket = hiddenAt.get(index);
    for (const reason of reasons) {
      const key = JSON.stringify(reason);
      if (!bucket.some((r) => JSON.stringify(r) === key)) bucket.push(reason);
    }
  };

  // 1) Constraints declared directly on this version (chain + local acl ops).
  for (let index = 0; index < originalChars.length; index += 1) {
    const result = studio.evaluateVersionChar(ann.id, version.version, index, readerId);
    if (!result.allowed) hide(index, result.reasons);
  }

  // 2) Quote segments: each copied character is additionally bound to the
  //    authorization of the exact source character it came from.
  const quoteOps = version.ops
    .filter((op) => op.type === "quote")
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const citations = [];
  quoteOps.forEach((op, ordinal) => {
    const sourceRef = { ...op.source };
    const evaluation = studio.evaluateSourceRange(sourceRef, readerId);

    for (const charResult of evaluation.charResults) {
      if (charResult.allowed) continue;
      const targetIndex = op.start + (charResult.index - sourceRef.start);
      if (targetIndex >= op.start && targetIndex < op.end) {
        hide(targetIndex, charResult.reasons);
      }
    }

    citations.push({
      schema: "privacy-citation/1",
      ordinal,
      id: op.id,
      opId: op.id,
      kind: "quote",
      span: { start: op.start, end: op.end },
      source: sourceRef,
      href: buildCitationHref(sourceRef),
      allowed: evaluation.allowed,
      clickable: evaluation.allowed,
      audit: evaluation.audit,
      visibleRanges: evaluation.visibleRanges,
      redactedRanges: evaluation.redactedRanges,
      denialReasons: dedupeReasons(evaluation.reasons),
      label: `引用 ${sourceRef.annotationId} · v${sourceRef.version} · 字符 ${sourceRef.start}–${sourceRef.end}`,
    });
  });

  // 3) Materialize one-for-one redaction so offsets stay stable.
  const renderedChars = originalChars.map((ch, index) =>
    hiddenAt.has(index) ? "█" : ch,
  );
  const hiddenIndices = [...hiddenAt.keys()].sort((a, b) => a - b);
  const redactedRuns = mergeRuns(hiddenIndices.map((index) => ({ start: index, end: index + 1 }))).map(
    (run) => {
      const reasons = [];
      for (let i = run.start; i < run.end; i += 1) {
        for (const reason of hiddenAt.get(i) ?? []) {
          const key = JSON.stringify(reason);
          if (!reasons.some((r) => JSON.stringify(r) === key)) reasons.push(reason);
        }
      }
      return { ...run, reasons: dedupeReasons(reasons) };
    },
  );

  return {
    schema: "privacy-annotation-view/1",
    ok: true,
    accessible: true,
    audit,
    annotationId: ann.id,
    author: ann.author,
    kind: ann.kind,
    parentId: ann.parentId,
    version: version.version,
    requestedVersion: options.version ?? null,
    readerId: reader.id,
    effectiveAudience: studio.effectiveAudience(ann.id),
    text: renderedChars.join(""),
    originalLength: originalChars.length,
    redacted: redactedRuns,
    citations,
  };
}

/**
 * Serialize a {@link renderAnnotation} view to a safe, self-contained HTML
 * fragment. Text is always escaped; citation links are emitted only for
 * clickable (currently authorised) citations.
 */
export function renderHtml(view) {
  if (!view || view.schema !== "privacy-annotation-view/1") {
    throw new TypeError("renderHtml expects a renderAnnotation() view");
  }
  const dataAttrs = ` data-annotation="${escapeHtmlAttribute(view.annotationId)}" data-version="${view.version}" data-reader="${escapeHtmlAttribute(view.readerId)}"`;

  if (!view.accessible) {
    const reasons = (view.denialReasons ?? [])
      .map((r) => escapeHtml(r.kind ?? "access-denied"))
      .join(" ");
    return (
      `<div class="priv-annotation priv-annotation--denied"${dataAttrs}>` +
      `<p class="priv-denied-message" data-reasons="${reasons}">该批注按当前权限不可见。</p>` +
      `</div>`
    );
  }

  const chars = toChars(view.text); // redaction replaced glyphs one-for-one
  const boundaries = new Set([0, chars.length]);
  for (const run of view.redacted ?? []) {
    boundaries.add(run.start);
    boundaries.add(run.end);
  }
  for (const citation of view.citations ?? []) {
    boundaries.add(citation.span.start);
    boundaries.add(citation.span.end);
  }
  const cuts = [...boundaries].filter((p) => p >= 0 && p <= chars.length).sort((a, b) => a - b);

  let body = "";
  for (let i = 0; i < cuts.length - 1; i += 1) {
    const start = cuts[i];
    const end = cuts[i + 1];
    if (end <= start) continue;
    const piece = chars.slice(start, end).join("");

    const redRun = (view.redacted ?? []).find((r) => r.start <= start && end <= r.end);
    const activeCitations = (view.citations ?? [])
      .filter((c) => c.span.start <= start && end <= c.span.end)
      .sort((a, b) => a.span.start - b.span.start || b.span.end - a.span.end);

    let html = escapeHtml(piece);
    if (redRun) {
      const title = escapeHtml(
        (redRun.reasons ?? []).map((r) => r.kind ?? "hidden").join(", "),
      );
      html = `<span class="priv-redacted" title="${title}" aria-label="已隐藏的受限字符">${html}</span>`;
    }
    // Wrap innermost citation first so nested spans are well-formed.
    for (const citation of [...activeCitations].reverse()) {
      const sourceAttrs =
        ` data-source-annotation="${escapeHtmlAttribute(citation.source.annotationId)}"` +
        ` data-source-version="${citation.source.version}"` +
        ` data-source-range="${citation.source.start}-${citation.source.end}"`;
      if (citation.clickable) {
        html =
          `<a class="priv-citation" href="${escapeHtmlAttribute(citation.href)}" ` +
          `data-citation="${escapeHtmlAttribute(citation.id)}"${sourceAttrs}>` +
          `${html}</a>`;
      } else {
        html =
          `<span class="priv-citation priv-citation--locked" aria-disabled="true" ` +
          `data-citation="${escapeHtmlAttribute(citation.id)}"${sourceAttrs} ` +
          `title="${escapeHtml("当前权限下不可查看该引用来源")}">${html}</span>`;
      }
    }
    body += html;
  }

  const citationList =
    view.citations.length > 0
      ? `<nav class="priv-citation-nav" aria-label="批注引用">` +
        `<ol class="priv-citation-list">` +
        view.citations
          .map((c) => {
            const meta = `${escapeHtml(c.source.annotationId)} v${c.source.version} [${c.source.start}-${c.source.end})`;
            if (c.clickable) {
              return (
                `<li><a class="priv-citation-link" href="${escapeHtmlAttribute(c.href)}" ` +
                `data-citation-link="${escapeHtmlAttribute(c.id)}">${escapeHtml(c.label)}</a>` +
                `<span class="priv-citation-meta">${meta}</span></li>`
              );
            }
            return (
              `<li><span class="priv-citation-link priv-citation-link--locked" ` +
              `data-citation-link="${escapeHtmlAttribute(c.id)}" aria-disabled="true">${escapeHtml(c.label)} ` +
              `<em>（按此刻权限不可点开）</em></span><span class="priv-citation-meta">${meta}</span></li>`
            );
          })
          .join("") +
        `</ol></nav>`
      : "";

  const auditBadge = view.audit ? `<span class="priv-audit-badge">审核员视图</span>` : "";
  return (
    `<article class="priv-annotation"${dataAttrs}>` +
    `<header class="priv-annotation-header"><span class="priv-annotation-author">${escapeHtml(view.author)}</span>` +
    `<span class="priv-annotation-version">v${view.version}</span>${auditBadge}</header>` +
    `<div class="priv-annotation-text">${body}</div>` +
    citationList +
    `</article>`
  );
}

/** Convenience: render and serialize to HTML in one call. */
export function renderAnnotationHtml(studio, options) {
  return renderHtml(renderAnnotation(studio, options));
}
