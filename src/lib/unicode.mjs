// Unicode helpers. All offsets in this library are code-point offsets
// (Array.from based), never UTF-16 code-unit offsets, so emoji and other
// supplementary-plane characters behave like single characters.

/**
 * Split a string into an array of code points.
 * @param {string} text
 * @returns {string[]}
 */
export function toCodePoints(text) {
  return Array.from(String(text ?? ''));
}

// Leading / trailing Hangul Jamo: when a Hangul syllable is represented as
// decomposed jamo, NFC composes a whole jamo run into syllables. The run
// must be treated as a single normalization group so offsets stay aligned.
// Stored as numeric ranges to keep every source literal pure ASCII.
const HANGUL_JAMO_RANGES = [
  [0x1100, 0x11ff], // Hangul Jamo
  [0xa960, 0xa97f], // Hangul Jamo Extended-A
  [0xd7b0, 0xd7ff], // Hangul Jamo Extended-B
  [0x316f, 0x316f], // compatibility jamo (single code point)
  [0xffa0, 0xffdf], // halfwidth Hangul
];

/**
 * @param {string} ch single code point
 * @returns {boolean}
 */
export function isHangulJamo(ch) {
  const cp = ch.codePointAt(0);
  return HANGUL_JAMO_RANGES.some(([lo, hi]) => cp >= lo && cp <= hi);
}

// General category M (combining marks). Jamo marks are handled via the
// isHangulJamo grouping above and are also covered by this test.
const MARK_RE = /\p{General_Category=Mark}/u;

/**
 * @param {string} ch single code point
 * @returns {boolean}
 */
export function isMark(ch) {
  return MARK_RE.test(ch);
}

// Unicode White_Space property; a run of these is folded into one U+0020.
const WHITE_SPACE_RE = /\p{White_Space}/u;

/**
 * @param {string} ch single code point
 * @returns {boolean}
 */
export function isWhitespace(ch) {
  return WHITE_SPACE_RE.test(ch);
}
