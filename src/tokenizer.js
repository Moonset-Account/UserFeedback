// MergeTokenizer: ordered-pair merge rules plus an embedding-id vocabulary.
//
// The vocabulary maps every final merged symbol (a byte sequence) to a model
// embedding id. Vocabularies are accepted as:
//   - a plain object { "symbol text": id }  (string keys are UTF-8 encoded),
//   - an array of [symbol, id] entries where symbol is a string | number[] |
//     Uint8Array,
//   - a Map whose keys are symbol text / byte arrays / Uint8Array.
// Internally all symbol keys are canonical comma-joined byte values.

import { toBytes, bytesKey } from './bytes.js';
import { tokenizeSpans, normalizeRules } from './merge.js';

/**
 * Build the canonical byteKey -> id map.
 * @param {Record<string, number>|Array<[unknown, number]>|Map<unknown, number>|null|undefined} vocab
 * @returns {Map<string, number>}
 */
function buildVocabMap(vocab) {
  /** @type {Map<string, number>} */
  const map = new Map();
  if (vocab === null || vocab === undefined) return map;

  const addEntry = (symbol, id) => {
    if (id === undefined) {
      throw new TypeError('vocabulary entry is missing an embedding id');
    }
    const key = bytesKey(toBytes(symbol));
    if (map.has(key) && map.get(key) !== id) {
      throw new RangeError(`conflicting vocabulary ids for symbol key ${key}`);
    }
    map.set(key, id);
  };

  if (vocab instanceof Map) {
    for (const [symbol, id] of vocab) addEntry(symbol, id);
  } else if (Array.isArray(vocab)) {
    for (const entry of vocab) {
      if (!Array.isArray(entry) || entry.length !== 2) {
        throw new TypeError('vocabulary array entries must be [symbol, id] pairs');
      }
      addEntry(entry[0], entry[1]);
    }
  } else if (typeof vocab === 'object') {
    for (const [symbol, id] of Object.entries(/** @type {Record<string, number>} */ (vocab))) {
      addEntry(symbol, id);
    }
  } else {
    throw new TypeError('vocab must be an object, a [symbol, id] array, or a Map');
  }
  return map;
}

export class MergeTokenizer {
  /**
   * @param {object} options
   * @param {string} [options.name]
   * @param {Array<unknown>} options.rules ordered adjacent-pair merge rules
   * @param {Record<string, number>|Array<[unknown, number]>|Map<unknown, number>} [options.vocab]
   */
  constructor({ name = 'merge-tokenizer', rules = [], vocab = {} } = {}) {
    this.name = name;
    this.rules = normalizeRules(rules);
    /** @type {Map<string, number>} */
    this.vocab = buildVocabMap(vocab);
    /** @type {Map<number, number[]>} */
    this.idToBytes = new Map();
    for (const [key, id] of this.vocab) {
      if (this.idToBytes.has(id)) {
        throw new RangeError(`${name}: duplicate embedding id ${String(id)}`);
      }
      this.idToBytes.set(id, key.split(',').map((part) => Number(part)));
    }
  }

  /** Number of vocabulary rows. */
  get vocabSize() {
    return this.vocab.size;
  }

  /**
   * Full tokenization result: final symbols, original-byte spans and ids.
   * Ids for symbols absent from the vocabulary are reported as `undefined`
   * instead of throwing.
   * @param {string|Array<number>|Uint8Array} input
   */
  tokenize(input) {
    const { bytes, nodes, events } = tokenizeSpans(input, this.rules);
    const symbols = nodes.map((node) => node.bytes.slice());
    const spans = nodes.map((node) => ({ start: node.start, end: node.end }));
    const ids = symbols.map((symbol) => this.vocab.get(bytesKey(symbol)));
    return { bytes, symbols, spans, ids, events };
  }

  /**
   * Encode input to embedding ids; throws if any final symbol lacks a vocab id.
   * @param {string|Array<number>|Uint8Array} input
   * @returns {number[]}
   */
  encode(input) {
    const { symbols, ids } = this.tokenize(input);
    const missingIndex = ids.findIndex((id) => id === undefined);
    if (missingIndex !== -1) {
      const symbol = symbols[missingIndex];
      throw new Error(
        `${this.name}: no embedding id for merged symbol bytes [${symbol.join(',')}]`,
      );
    }
    return /** @type {number[]} */ (ids);
  }

  /**
   * Encode, returning `null` when a produced symbol has no vocabulary id.
   * @param {string|Array<number>|Uint8Array} input
   * @returns {number[]|null}
   */
  encodeOrNull(input) {
    try {
      return this.encode(input);
    } catch {
      return null;
    }
  }

  /**
   * Encode with explicit missing-symbol diagnostics.
   * @param {string|Array<number>|Uint8Array} input
   * @returns {{ids: Array<number|null>, missing: Array<{index:number, bytes:number[]}>}}
   */
  encodeDetailed(input) {
    const { symbols, ids } = this.tokenize(input);
    /** @type {Array<number|null>} */
    const safeIds = ids.map((id) => (id === undefined ? null : id));
    const missing = [];
    symbols.forEach((symbol, index) => {
      if (ids[index] === undefined) missing.push({ index, bytes: symbol.slice() });
    });
    return { ids: safeIds, missing };
  }

  /** Byte sequence of the vocabulary symbol behind an embedding id. */
  bytesOfId(id) {
    const symbol = this.idToBytes.get(id);
    return symbol === undefined ? null : symbol.slice();
  }

  /** Whether an embedding id exists in this vocabulary. */
  hasId(id) {
    return this.idToBytes.has(id);
  }
}
