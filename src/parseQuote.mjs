// Normalize the editor's quotation input into a deterministic list of segments.
//
// Accepted shapes
// ---------------
// 1. Flat word array (no ellipses):
//      ["we", "were", "promised", "support"]
//
// 2. Structured segments (ellipses split the quotation):
//      [
//        { type: "text", words: ["we", "were"] },
//        { type: "ellipsis" },
//        { type: "text", words: ["support"] }
//      ]
//
// An ellipsis segment may also be written as { words: ["..."] }. The exported
// ELLIPSIS constant holds the canonical marker ("...").

export const ELLIPSIS = '...';
export const SEGMENT_TEXT = 'text';
export const SEGMENT_ELLIPSIS = 'ellipsis';

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/**
 * Convert any supported quotation input into normalized segments.
 * @param {Array} quote
 * @returns {Array<{type:'text'|'ellipsis', words?: string[]}>}
 */
export function parseQuoteSegments(quote) {
  if (!Array.isArray(quote)) {
    throw new TypeError('quote must be an array of words or segment objects');
  }

  const looksStructured = quote.some(
    (item) =>
      isPlainObject(item) &&
      (Object.prototype.hasOwnProperty.call(item, 'type') ||
        Object.prototype.hasOwnProperty.call(item, 'words')),
  );

  if (!looksStructured) {
    for (const word of quote) {
      if (typeof word !== 'string') {
        throw new TypeError('a flat quote must contain only string words');
      }
    }
    // Speaker is attached later by verifyCitation from its top-level option.
    return quote.length === 0 ? [] : [{ type: SEGMENT_TEXT, words: quote.slice() }];
  }

  const normalized = [];
  for (const item of quote) {
    if (!isPlainObject(item)) {
      throw new TypeError('structured quote entries must be objects');
    }
    const type = item.type ?? SEGMENT_TEXT;

    if (type === SEGMENT_ELLIPSIS) {
      if (item.words !== undefined && !(Array.isArray(item.words) && item.words.length === 0)) {
        throw new TypeError('ellipsis segments carry no words');
      }
      normalized.push({ type: SEGMENT_ELLIPSIS });
      continue;
    }

    if (type !== SEGMENT_TEXT) {
      throw new TypeError(`unknown segment type: ${String(type)}`);
    }

    if (!Array.isArray(item.words)) {
      throw new TypeError('text segments require a words array');
    }
    // Shorthand: { words: ["..."] } means an ellipsis.
    if (item.words.length === 1 && item.words[0] === ELLIPSIS) {
      normalized.push({ type: SEGMENT_ELLIPSIS });
      continue;
    }
    for (const word of item.words) {
      if (typeof word !== 'string') {
        throw new TypeError('segment words must be strings');
      }
    }
    const textSegment = { type: SEGMENT_TEXT, words: item.words.slice() };
    if (item.speaker !== undefined) {
      if (typeof item.speaker !== 'string') {
        throw new TypeError('segment speaker must be a string');
      }
      textSegment.speaker = item.speaker;
    }
    normalized.push(textSegment);
  }

  return normalized;
}
