// Abbreviation table + left-to-right longest-match conversion into Braille cells.
//
// Matching rules (see README for the contract):
//   * At every source position all table patterns starting there are tried and
//     the LONGEST pattern wins (ties keep table insertion order).
//   * Patterns are literal strings and may contain spaces, so an abbreviation
//     can span several words ("to be" -> one contracted cell group).
//   * Punctuation is a hard boundary: a match span that contains a punctuation
//     character is invalid, and a punctuation character is always emitted as its
//     own cell(s). Whitespace (word separators) is NOT punctuation and may be
//     inside a cross-word pattern.
//   * Every produced cell carries a half-open source range [start, end) into the
//     input string so the display layer can build bidirectional maps.

import { glyphForMask, maskFromGlyph, normalizeAlphabet } from './braille.js';

const PUNCTUATION_PROPERTY = /\p{P}/u;

export function defaultIsPunctuation(ch) {
  return PUNCTUATION_PROPERTY.test(ch);
}

export function normalizePunctuation(predicate) {
  return typeof predicate === 'function' ? predicate : defaultIsPunctuation;
}

function isWhitespace(ch) {
  return /\s/u.test(ch);
}

/**
 * Normalise an abbreviation's cell specification into an array of masks.
 * Accepted shapes:
 *   cells: [0x01, 0x03]      array of dot masks
 *   cells: '⠁⠃'              string of Braille glyphs (U+2800..U+28FF)
 *   cells: 'ab'              plain text encoded with the alphabet
 *   braille: '⠁⠃'           explicit Braille glyph string
 *   text/replacement: 'hlo'  replacement text encoded with the alphabet
 */
function normalizeCellSpec(spec, alphabet) {
  if (typeof spec === 'number' && Number.isInteger(spec)) return [spec & 0x3f];

  if (typeof spec === 'string') {
    const chars = Array.from(spec);
    const allBraille = chars.every((ch) => {
      const cp = ch.codePointAt(0);
      return cp >= 0x2800 && cp <= 0x28ff;
    });
    if (allBraille) return chars.map(maskFromGlyph);
    return chars.flatMap((ch) => alphabet.encode(ch));
  }

  if (Array.isArray(spec)) {
    if (spec.length > 0 && spec.every((v) => typeof v === 'number' && Number.isInteger(v))) {
      return spec.map((m) => m & 0x3f);
    }
    if (spec.every((v) => typeof v === 'string')) {
      return spec.flatMap((part) => normalizeCellSpec(part, alphabet));
    }
  }

  throw new TypeError(
    'Abbreviation cells must be an integer mask, a mask array, a Braille glyph string, or plain text',
  );
}

export class AbbreviationTable {
  /**
   * @param {Array<{pattern:string, cells?:*, braille?:*, text?:string, replacement?:string}>} [entries]
   * @param {{alphabet?:object, isPunctuation?:(ch:string)=>boolean}} [options]
   */
  constructor(entries = [], options = {}) {
    this.alphabet = normalizeAlphabet(options.alphabet);
    this.isPunctuation = normalizePunctuation(options.isPunctuation);
    /** @type {Array<{pattern:string, cells:number[], order:number}>} */
    this.records = [];
    for (const [order, entry] of entries.entries()) this.add(entry, order);
  }

  get size() {
    return this.records.length;
  }

  add(entry, order = this.records.length) {
    if (!entry || typeof entry.pattern !== 'string' || entry.pattern.length === 0) {
      throw new TypeError('Every abbreviation entry needs a non-empty string "pattern"');
    }
    let spec;
    if (entry.cells !== undefined) spec = entry.cells;
    else if (entry.braille !== undefined) spec = entry.braille;
    else if (entry.text !== undefined) spec = entry.text;
    else if (entry.replacement !== undefined) spec = entry.replacement;
    else {
      throw new TypeError(`Abbreviation ${JSON.stringify(entry.pattern)} needs cells/braille/text`);
    }
    const cells = normalizeCellSpec(spec, this.alphabet);
    if (cells.length === 0) {
      throw new TypeError(`Abbreviation ${JSON.stringify(entry.pattern)} produced no cells`);
    }
    this.records.push({ pattern: entry.pattern, cells, order });
    return this;
  }

  /** True when the pattern itself crosses a punctuation character. */
  patternCrossesPunctuation(record) {
    for (const ch of Array.from(record.pattern)) {
      if (this.isPunctuation(ch)) return true;
    }
    return false;
  }

  /**
   * Find the winning abbreviation at UTF-16 code-unit index `i` of `text`.
   * Returns the record (longest valid match, table order on ties) or null.
   */
  matchAt(text, i) {
    let best = null;
    for (const record of this.records) {
      const pattern = record.pattern;
      if (text.startsWith(pattern, i) === false) continue;
      if (this.patternCrossesPunctuation(record)) continue; // punctuation ends the match
      if (
        best === null
        || pattern.length > best.pattern.length
        || (pattern.length === best.pattern.length && record.order < best.order)
      ) {
        best = record;
      }
    }
    return best;
  }
}

function makeCell(init) {
  return {
    index: init.index,
    mask: init.mask,
    glyph: glyphForMask(init.mask),
    kind: init.kind, // 'abbreviation' | 'punctuation' | 'space' | 'character'
    source: { start: init.source.start, end: init.source.end },
    ...(init.pattern !== undefined ? { pattern: init.pattern } : {}),
    ...(init.role !== undefined ? { role: init.role } : {}),
  };
}

/**
 * Convert plain text into Braille cells using the abbreviation rules.
 *
 * @param {string} text source text (JS string offsets / UTF-16 code units)
 * @param {AbbreviationTable|Array} [tableLike] table instance or raw entries
 * @param {{alphabet?:object, isPunctuation?:Function}} [options]
 * @returns {{text:string, cells:Array, glyphs:string, matches:Array}}
 */
export function convertToBraille(text, tableLike = [], options = {}) {
  const source = String(text ?? '');
  const table = tableLike instanceof AbbreviationTable
    ? tableLike
    : new AbbreviationTable(tableLike, options);
  const isPunctuation = options.isPunctuation
    ? normalizePunctuation(options.isPunctuation)
    : table.isPunctuation;
  const alphabet = options.alphabet ? normalizeAlphabet(options.alphabet) : table.alphabet;

  const cells = [];
  const matches = [];
  let i = 0;

  while (i < source.length) {
    const record = table.matchAt(source, i);

    if (record) {
      const start = i;
      const end = i + record.pattern.length;
      const cellStart = cells.length;
      record.cells.forEach((mask, k) => {
        cells.push(makeCell({
          index: cells.length,
          mask,
          kind: 'abbreviation',
          source: { start, end },
          pattern: record.pattern,
          role: k === 0 ? 'first' : 'rest',
        }));
      });
      matches.push({
        pattern: record.pattern,
        start,
        end,
        cellStart,
        cellEnd: cells.length,
      });
      i = end;
      continue;
    }

    const ch = source[i];
    const masks = alphabet.encode(ch);
    const kind = isPunctuation(ch)
      ? 'punctuation'
      : isWhitespace(ch)
        ? 'space'
        : 'character';
    for (const mask of masks) {
      cells.push(makeCell({
        index: cells.length,
        mask,
        kind,
        source: { start: i, end: i + 1 },
      }));
    }
    i += 1;
  }

  return {
    text: source,
    cells,
    glyphs: cells.map((c) => c.glyph).join(''),
    matches,
  };
}
