// Synthetic 6-dot Braille cell encoding.
//
// A cell is a 6-bit mask where dot n maps to bit (n - 1), matching the
// Unicode Braille Patterns block U+2800..U+28FF: glyph = U+2800 + mask.
// Letter masks follow the standard English Braille dot assignments; the
// remaining punctuation/fallback mappings are a fixed deterministic synthetic
// alphabet (the task is about cell routing and mapping, not grade-2 fidelity).

export const PLACEHOLDER_MASK = 0x3f; // dots 1-2-3-4-5-6 -> glyph "⠿"

export const DOT_BITS = Object.freeze({
  1: 0x01,
  2: 0x02,
  3: 0x04,
  4: 0x08,
  5: 0x10,
  6: 0x20,
});

export function maskFromDots(dots) {
  let mask = 0;
  for (const d of dots) mask |= DOT_BITS[d] ?? 0;
  return mask & 0x3f;
}

export function glyphForMask(mask) {
  return String.fromCodePoint(0x2800 + ((Number(mask) | 0) & 0x3f));
}

export function maskFromGlyph(glyph) {
  const cp = String(glyph).codePointAt(0);
  if (!Number.isInteger(cp) || cp < 0x2800 || cp > 0x28ff) {
    throw new TypeError(
      `Expected a Braille glyph in U+2800..U+28FF, got ${JSON.stringify(glyph)}`,
    );
  }
  return cp - 0x2800;
}

// Standard dot masks for a-z (dot n -> bit n-1).
const LETTER_MASKS = Object.freeze({
  a: 0x01, b: 0x03, c: 0x09, d: 0x19, e: 0x11, f: 0x0b, g: 0x1b, h: 0x13,
  i: 0x0a, j: 0x1a, k: 0x05, l: 0x07, m: 0x0d, n: 0x1d, o: 0x15, p: 0x0f,
  q: 0x1f, r: 0x17, s: 0x0e, t: 0x1e, u: 0x25, v: 0x27, w: 0x3a, x: 0x2d,
  y: 0x3d, z: 0x35,
});

export const CAPITAL_SIGN = 0x20; // dot 6 -> "⠠"
export const NUMBER_SIGN = 0x3c;  // dots 3-4-5-6 -> "⠼"

const DIGIT_TO_LETTER = Object.freeze({
  1: 'a', 2: 'b', 3: 'c', 4: 'd', 5: 'e',
  6: 'f', 7: 'g', 8: 'h', 9: 'i', 0: 'j',
});

// Fixed deterministic punctuation masks (synthetic, see module header).
const PUNCTUATION_MASKS = Object.freeze({
  ',': 0x02, '，': 0x02, // dot 2
  ';': 0x06, '；': 0x06, // dots 2-3
  ':': 0x12, '：': 0x12, // dots 2-5
  '.': 0x32, '。': 0x32, // dots 2-5-6
  '!': 0x16, '！': 0x16, // dots 2-3-5
  '?': 0x26, '？': 0x26, // dots 2-3-6
  "'": 0x04, '’': 0x04, '‘': 0x04, // dot 3
  '-': 0x24, '–': 0x24, '—': 0x24, '－': 0x24, // dots 3-6
  '、': 0x02,
  '(' : 0x0e, '（': 0x0e, // dots 2-3-4 (synthetic bracket)
  ')' : 0x1e, '）': 0x1e, // dots 2-3-4-5 (synthetic bracket)
  '"': 0x10, '“': 0x10, '”': 0x10, // dot 5 (synthetic quote)
});

function fallbackMask(ch) {
  // Always non-blank and deterministic for characters outside the tables.
  return 1 + (ch.codePointAt(0) % 63);
}

export const defaultAlphabet = Object.freeze({
  name: 'default-synthetic-6dot',

  /**
   * Encode one source character into zero-or-more cell masks.
   * Uppercase letters yield [capital sign, letter mask]; digits yield
   * [number sign, letter mask]; whitespace yields a single blank cell.
   * @param {string} ch a single UTF-16 code unit (synthetic inputs are BMP)
   * @returns {number[]} masks in reading order
   */
  encode(ch) {
    if (typeof ch !== 'string' || ch.length === 0) return [0x00];
    if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') return [0x00];

    const lower = ch.toLowerCase();
    const letterMask = LETTER_MASKS[lower];
    if (letterMask !== undefined) {
      if (ch >= 'A' && ch <= 'Z') return [CAPITAL_SIGN, letterMask];
      return [letterMask];
    }

    const digitLetter = DIGIT_TO_LETTER[ch];
    if (digitLetter !== undefined) {
      return [NUMBER_SIGN, LETTER_MASKS[digitLetter]];
    }

    const punctMask = PUNCTUATION_MASKS[ch];
    if (punctMask !== undefined) return [punctMask];

    return [fallbackMask(ch)];
  },
});

/**
 * Normalise an alphabet option into an object with an `encode(ch)` method.
 * Accepts an encoder object or a plain map of character -> mask | mask[].
 */
export function normalizeAlphabet(alphabet) {
  if (alphabet == null) return defaultAlphabet;
  if (typeof alphabet.encode === 'function') return alphabet;

  const map = alphabet;
  return {
    name: map.name ?? 'custom-alphabet',
    encode(ch) {
      if (Object.prototype.hasOwnProperty.call(map, ch)) {
        const value = map[ch];
        if (Array.isArray(value)) return value.map((m) => m & 0x3f);
        if (Number.isInteger(value)) return [value & 0x3f];
      }
      return defaultAlphabet.encode(ch);
    },
  };
}
