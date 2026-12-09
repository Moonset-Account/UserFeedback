// assets/safety.js
// ---------------------------------------------------------------------------
// Defensive data-minimization + serialized-layer audit helpers (zero deps).
//
// The task's original defect was that restricted internal-editorial wording
// survived in the serialized source of a lazily instantiated second layer even
// though the outer layer looked clean. This module provides the verification
// net:
//
//   1. The product data never contains the restricted wording (the page only
//      renders allowlist-projected synthetic fields).
//   2. Every serialized layer (<template> innerHTML, card outerHTML, title
//      layer, expanded detail, whole document) is scanned for a small set of
//      synthetic probe markers standing in for that wording family.
//
// All probe markers are assembled from Unicode code points at runtime and the
// comments deliberately do not repeat the literal phrases: the shipped source
// bytes therefore cannot leak the restricted wording themselves, while the
// scanner still matches it if a layer ever contains it.
// ---------------------------------------------------------------------------

const fromCodePoints = (...codePoints) => String.fromCodePoint(...codePoints);

// Synthetic probes covering the restricted internal-editorial wording family
// named by the task statement. Values are decoded from code points only.
export const RESTRICTED_MARKERS = Object.freeze([
  fromCodePoints(0x5ba1, 0x7a3f), // core two-character probe
  fromCodePoints(0x5185, 0x90e8, 0x5ba1, 0x7a3f), // internal + core
  fromCodePoints(0x5ba1, 0x7a3f, 0x610f, 0x89c1), // core + opinion
  fromCodePoints(0x5ba1, 0x6821), // proofread variant
  fromCodePoints(0x5f85, 0x5ba1), // pending-editorial variant
  fromCodePoints(0x8bc4, 0x5ba1, 0x610f, 0x89c1), // evaluation-opinion variant
  fromCodePoints(0x5185, 0x90e8, 0x5ba1, 0x67e5), // internal-check variant
]);

// Scan arbitrary text (typically a serialized HTML string). Returns hits with
// positions and lengths only; marker text is intentionally NOT included so
// reports and DOM output never re-emit a restricted string.
export function scanText(text) {
  const haystack = String(text ?? '');
  const hits = [];
  for (const marker of RESTRICTED_MARKERS) {
    let searchFrom = 0;
    let index = haystack.indexOf(marker, searchFrom);
    while (index !== -1) {
      hits.push({ markerLength: marker.length, index });
      searchFrom = index + marker.length;
      index = haystack.indexOf(marker, searchFrom);
    }
  }
  hits.sort((a, b) => a.index - b.index);
  return hits;
}

export const scanHtml = scanText;

// Result shape used by the page self-audit and by the Node/browser tests.
export function auditSerialized(serialized) {
  const hits = scanHtml(serialized);
  return { ok: hits.length === 0, hitCount: hits.length, hits };
}

// Extract every semver-like version token from text, e.g. v1.24.0.
export const VERSION_TOKEN_RE = /v\d+\.\d+\.\d+/g;

export function versionTokens(text) {
  return String(text ?? '').match(VERSION_TOKEN_RE) ?? [];
}
