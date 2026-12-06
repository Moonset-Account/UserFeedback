/**
 * Character (code-point) helpers. All segment offsets in this module are
 * half-open ranges of Unicode code points, never UTF-16 units, so emoji and
 * other astral characters count as one character.
 */

export function toChars(value) {
  return Array.from(value == null ? "" : String(value));
}

export function charLength(value) {
  return toChars(value).length;
}

export function sliceChars(value, start, end) {
  const chars = toChars(value);
  return chars.slice(start, end).join("");
}

/** One replacement glyph per hidden code point keeps every offset aligned. */
export const REDACTION_GLYPH = "█"; // █

export function redactRange(text, start, end, glyph = REDACTION_GLYPH) {
  const chars = toChars(text);
  for (let i = start; i < end && i < chars.length; i += 1) {
    chars[i] = glyph;
  }
  return chars.join("");
}

/** Merge sorted, half-open [start,end) runs that overlap or touch. */
export function mergeRuns(runs) {
  const sorted = runs
    .filter((r) => r && Number.isInteger(r.start) && Number.isInteger(r.end) && r.end > r.start)
    .map((r) => ({ start: r.start, end: r.end }))
    .sort((a, b) => a.start - b.start || a.end - b.end);
  const merged = [];
  for (const run of sorted) {
    const last = merged[merged.length - 1];
    if (last && run.start <= last.end) {
      last.end = Math.max(last.end, run.end);
    } else {
      merged.push({ ...run });
    }
  }
  return merged;
}

export function rangesContain(range, index) {
  return range.start <= index && index < range.end;
}

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function escapeHtmlAttribute(value) {
  return escapeHtml(value);
}
