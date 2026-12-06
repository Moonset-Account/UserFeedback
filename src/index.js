/**
 * Privacy-aware annotation publishing module — public API.
 *
 * @example
 * import { createStudio } from "./src/index.js";
 *
 * const studio = createStudio({
 *   readers: [
 *     { id: "alice", groups: ["reviewers"] },
 *     { id: "bob", groups: [] },
 *     { id: "auditor-1", roles: ["auditor"] },
 *   ],
 *   annotations: [ /* versioned annotations + character segment ops *\/ ],
 *   authChanges: [ /* grant / revoke / set ledger entries *\/ ],
 * });
 *
 * const view = studio.render({ annotationId: "R1", version: 1, readerId: "bob" });
 * const html = studio.renderToHtml({ annotationId: "R1", readerId: "alice" });
 * const link = studio.resolveCitation("bob", view.citations[0]);
 * const trail = studio.traceProvenance("auditor-1", { annotationId: "R1", version: 1, start: 0, end: 4 });
 */

import { Studio, createStudio } from "./studio.js";
import { renderAnnotation, renderHtml, renderAnnotationHtml } from "./render.js";
import {
  AUDITOR_ROLE,
  audienceAllows,
  intersectAudiences,
  normalizeAudience,
  principalIds,
} from "./acl.js";
import {
  buildCitationHref,
  citationKey,
  normalizeSourceRef,
  parseCitationHref,
} from "./citation.js";
import {
  charLength,
  escapeHtml,
  sliceChars,
  toChars,
  REDACTION_GLYPH,
} from "./text.js";
import { PrivacyStudioError } from "./errors.js";

// Ergonomic instance methods (core state/evaluation lives on Studio).
Studio.prototype.render = function render(options) {
  return renderAnnotation(this, options);
};
Studio.prototype.renderHtml = function renderViewHtml(optionsOrView) {
  if (optionsOrView && optionsOrView.schema === "privacy-annotation-view/1") {
    return renderHtml(optionsOrView);
  }
  return renderHtml(renderAnnotation(this, optionsOrView ?? {}));
};
Studio.prototype.renderToHtml = function renderToHtml(options) {
  return renderAnnotationHtml(this, options);
};

export {
  // main factory + class
  createStudio,
  Studio,
  // rendering
  renderAnnotation,
  renderHtml,
  renderAnnotationHtml,
  // authorization primitives
  AUDITOR_ROLE,
  audienceAllows,
  intersectAudiences,
  normalizeAudience,
  principalIds,
  // citation references
  buildCitationHref,
  citationKey,
  normalizeSourceRef,
  parseCitationHref,
  // text helpers
  charLength,
  escapeHtml,
  sliceChars,
  toChars,
  REDACTION_GLYPH,
  // errors
  PrivacyStudioError,
};

export default {
  createStudio,
  Studio,
  renderAnnotation,
  renderHtml,
  renderAnnotationHtml,
};
