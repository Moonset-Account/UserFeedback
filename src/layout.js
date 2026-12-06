// Word-boundary typesetting engine.
//
// The body is an ordered token stream ("已分词正文"). Each token is a logical
// word with a stable index (and optional id). Tokens may carry `sep`, the glue
// characters emitted AFTER the token inside a composed line (default: a single
// space). Two consecutive name tokens with `sep: ''` are directly adjacent in
// the character stream, which is what allows a ligature rule to trigger across
// the pseudonym junction.
//
// Line breaking is greedy at logical-word boundaries: a line keeps adding
// tokens while the FULLY SHAPED candidate line (char widths + kerning +
// priority ligatures over the whole stream) fits `lineWidth`. The width of a
// candidate is never approximated by summing isolated word widths, because
// cross-boundary kerning/ligatures can change it.

import { normalizeMetrics, codePoints, measureText } from './metrics.js';
import { buildLineReceipt } from './credentials.js';

const FIT_EPS = 1e-9;

/**
 * Normalize the tokenized body.
 *
 * Accepted token forms:
 *   - "word"                       -> { id: "3", text: "word", sep: " " }
 *   - { id, text, sep }            -> explicit glue after the token
 *   - { text, separator|glue }     -> alias for sep
 *   - { text, space: false }       -> sep: ""
 *   - { text, nameId }             -> optional pre-tagging of a name occurrence
 */
export function normalizeBody(body) {
  if (!Array.isArray(body)) {
    throw new TypeError('body must be an array of token strings or token objects');
  }
  return body.map((raw, index) => {
    if (typeof raw === 'string') {
      return { index, id: String(index), text: raw, sep: ' ', nameId: null };
    }
    if (raw == null || typeof raw !== 'object') {
      throw new TypeError(`body token #${index} must be a string or an object`);
    }
    const text = raw.text == null ? '' : String(raw.text);
    let sep;
    if (raw.sep !== undefined && raw.sep !== null) sep = String(raw.sep);
    else if (raw.separator !== undefined && raw.separator !== null) sep = String(raw.separator);
    else if (raw.glue !== undefined && raw.glue !== null) sep = String(raw.glue);
    else if (raw.space === false) sep = '';
    else sep = ' ';
    return {
      index,
      id: raw.id == null ? String(index) : String(raw.id),
      text,
      sep,
      nameId: raw.nameId == null ? null : String(raw.nameId),
    };
  });
}

/**
 * Compose the exact character stream for a line made of `indices`.
 * `rendered` is an array indexed by body token index giving the (possibly
 * redacted) surface text; it defaults to each token's original text.
 *
 * Returns `{ text, chars, owners }` where `owners[i]` attributes stream
 * character `i` to `{ tokenIndex, part: 'word'|'glue' }`.
 */
export function composeLine(tokens, indices, rendered) {
  const chars = [];
  const owners = [];
  for (let k = 0; k < indices.length; k += 1) {
    const tokenIndex = indices[k];
    const token = tokens[tokenIndex];
    if (!token) throw new Error(`unknown token index ${tokenIndex}`);
    const word =
      rendered && rendered[tokenIndex] != null ? String(rendered[tokenIndex]) : token.text;
    for (const ch of codePoints(word)) {
      chars.push(ch);
      owners.push({ tokenIndex, part: 'word' });
    }
    if (k < indices.length - 1) {
      for (const ch of codePoints(token.sep)) {
        chars.push(ch);
        owners.push({ tokenIndex, part: 'glue' });
      }
    }
  }
  return { text: chars.join(''), chars, owners };
}

/** Shape and measure one index group. */
export function measureIndices(tokens, indices, rendered, metricsInput) {
  const m = normalizeMetrics(metricsInput);
  const composed = composeLine(tokens, indices, rendered);
  const measurement = measureText(composed.text, m);
  return { composed, measurement };
}

function assertPositiveLineWidth(lineWidth) {
  const w = Number(lineWidth);
  if (!Number.isFinite(w) || w <= 0) {
    throw new Error('layout.lineWidth must be a positive number in metric units');
  }
  return w;
}

/**
 * Greedy word-boundary layout.
 *
 * @param {Array} body raw or normalized body tokens
 * @param {string[]|null} rendered per-index replacement text (null => original)
 * @param {object} metrics metric table
 * @param {object} rules `{ lineWidth, longWordPolicy?: 'overflow'|'throw',
 *                         breakBetween?: (prev,next)=>boolean }`
 * @returns {object[]} line receipts in reading order, each with tokenIndices
 *                     and a width credential
 */
export function layoutLines(body, rendered, metricsInput, rules = {}) {
  const tokens = normalizeBody(body);
  if (tokens.length === 0) return [];
  const m = normalizeMetrics(metricsInput);
  const lineWidth = assertPositiveLineWidth(rules.lineWidth);
  const longWordPolicy = rules.longWordPolicy ?? 'overflow';
  if (longWordPolicy !== 'overflow' && longWordPolicy !== 'throw') {
    throw new Error(`unsupported longWordPolicy ${JSON.stringify(longWordPolicy)}`);
  }
  const breakBetween = typeof rules.breakBetween === 'function' ? rules.breakBetween : null;

  const groups = [];
  let current = [];

  const singleFitsOrThrow = (idx) => {
    if (longWordPolicy !== 'throw') return;
    const { measurement } = measureIndices(tokens, [idx], rendered, m);
    if (measurement.width > lineWidth + FIT_EPS) {
      throw new Error(
        `token #${idx} (${JSON.stringify(tokens[idx].text)}) measures ${measurement.width} ` +
          `and exceeds lineWidth ${lineWidth}`,
      );
    }
  };

  for (let idx = 0; idx < tokens.length; idx += 1) {
    if (current.length > 0 && breakBetween) {
      const prev = current[current.length - 1];
      if (breakBetween(tokens[prev], tokens[idx]) === false) {
        groups.push(current);
        current = [idx];
        singleFitsOrThrow(idx);
        continue;
      }
    }

    const candidate = current.length > 0 ? [...current, idx] : [idx];
    const { measurement } = measureIndices(tokens, candidate, rendered, m);

    if (current.length === 0) {
      current = [idx];
      if (measurement.width > lineWidth + FIT_EPS && longWordPolicy === 'throw') {
        throw new Error(
          `token #${idx} (${JSON.stringify(tokens[idx].text)}) measures ${measurement.width} ` +
            `and exceeds lineWidth ${lineWidth}`,
        );
      }
    } else if (measurement.width <= lineWidth + FIT_EPS) {
      current.push(idx);
    } else {
      groups.push(current);
      current = [idx];
      singleFitsOrThrow(idx);
    }
  }
  if (current.length > 0) groups.push(current);

  return groups.map((indices, lineIndex) => {
    const { composed, measurement } = measureIndices(tokens, indices, rendered, m);
    return buildLineReceipt({
      lineIndex,
      tokenIndices: indices,
      composed,
      measurement,
      metrics: m,
      lineWidth,
    });
  });
}

/** Convenience: the inclusive last token index of every laid line. */
export function lineEndIndices(receipts) {
  return receipts.map((r) => r.tokenIndices[r.tokenIndices.length - 1]);
}
