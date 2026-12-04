// Outbound buffer for real-time confidential-interview captions.
//
// The transcriber publishes provisional word lists. Only a prefix of a
// segment is finalized (`finalizedCount`); the remaining words (normally the
// changing tail of the last word) may be replaced by later updates.
//
// This buffer appends text to the receiver only when the text is:
//   1. finalized, and
//   2. part of the longest prefix that cannot still grow into a sensitive
//      phrase with a future word.
//
// A complete sensitive phrase is emitted as one mask symbol. Hits that
// overlap are unioned and emitted as a single mask.

const DEFAULT_MASK = '█'; // FULL BLOCK: one visible symbol per merged hit.
const DEFAULT_SEGMENT_ID = 'default';

export class CaptionRedactor {
  /**
   * @param {object} options
   * @param {Array} [options.phrases] phrase specs, each an array of word entries
   *   (string = required word, {optional: 'word'} = an optional word at that
   *   position, or {word, optional:true}). A spec may also be an object with
   *   a `words` or `tokens` array.
   * @param {string} [options.mask='█'] one mask symbol per merged hit
   * @param {string} [options.separator=''] text inserted between emitted
   *   word pieces
   * @param {boolean} [options.caseSensitive=true]
   * @param {(chunk:string)=>void} [options.onAppend] called for every
   *   appended outbound chunk
   */
  constructor({
    phrases = [],
    mask = DEFAULT_MASK,
    separator = '',
    caseSensitive = true,
    onAppend = null,
  } = {}) {
    if (!Array.isArray(phrases)) throw new TypeError('phrases must be an array');
    if (typeof mask !== 'string' || mask.length === 0) {
      throw new TypeError('mask must be a non-empty string');
    }
    if (typeof separator !== 'string') {
      throw new TypeError('separator must be a string');
    }
    if (onAppend !== null && typeof onAppend !== 'function') {
      throw new TypeError('onAppend must be a function or null');
    }

    this.caseSensitive = Boolean(caseSensitive);
    this.patterns = phrases.map((phrase, index) =>
      buildPattern(phrase, index, this.caseSensitive),
    );
    this.mask = mask;
    this.separator = separator;
    this.onAppend = onAppend;

    this.active = null;
    this._closed = new Map(); // segmentId -> segment state, for resend dedupe
    this._out = [];
    this._history = [];
    this._hasEmitted = false;
    this.maskCount = 0;
    this.appendedPieceCount = 0;
  }

  /**
   * Replace the full snapshot of a segment's word list. Safe to resend
   * repeatedly: already committed words are never emitted twice. Frozen
   * words (indices < finalizedCount) are immutable; only words at or after
   * `finalizedCount` may change.
   *
   * @param {object} event
   * @param {string} [event.segmentId='default']
   * @param {Array<string|{text:string}>} event.words full current word list
   * @param {number} [event.finalizedCount=words.length] frozen prefix length
   */
  ingest(event = {}) {
    const segmentId = event.segmentId ?? DEFAULT_SEGMENT_ID;
    const words = normalizeWords(event.words);
    const finalizedCount =
      event.finalizedCount === undefined ? words.length : event.finalizedCount;
    assertCount(finalizedCount, words.length, 'finalizedCount');

    const closed = this._closed.get(segmentId);
    if (closed) {
      return this._resendClosed(closed, words, finalizedCount);
    }

    const seg = this._ensureSegment(segmentId);
    this._applySnapshot(seg, words, finalizedCount);
    this._flush(seg, false);
    return this;
  }

  /**
   * Add a word to the active segment's provisional list (batching by word).
   * With `final: true`, all words up to and including this word become
   * finalized.
   *
   * @param {object} event
   * @param {string} [event.segmentId='default']
   * @param {string|{text:string}} event.word
   * @param {boolean} [event.final=false]
   */
  appendWord(event = {}) {
    const segmentId = event.segmentId ?? DEFAULT_SEGMENT_ID;
    if (!('word' in event)) throw new TypeError('appendWord requires a word');
    const word = normalizeWord(event.word, 'word');
    const seg = this._ensureSegment(segmentId);
    seg.words.push(word);
    if (event.final === true) {
      this._freezeTo(seg, seg.words.length);
      this._flush(seg, false);
    }
    return this;
  }

  /** Convenience: append a word and finalize all provisional words. */
  appendFinalWord(event = {}) {
    return this.appendWord({ ...event, final: true });
  }

  /**
   * Freeze the first `count` words of the active segment. Monotonic.
   *
   * @param {object} event
   * @param {string} [event.segmentId='default']
   * @param {number} [event.count=words.length]
   */
  finalizeWords(event = {}) {
    const segmentId = event.segmentId ?? DEFAULT_SEGMENT_ID;
    const seg = this._ensureSegment(segmentId);
    const count = event.count === undefined ? seg.words.length : event.count;
    assertCount(count, seg.words.length, 'count');
    if (count < seg.finalizedCount) {
      throw new Error(
        `finalizedCount cannot regress (${seg.finalizedCount} -> ${count})`,
      );
    }
    this._freezeTo(seg, count);
    this._flush(seg, false);
    return this;
  }

  /**
   * End a segment. Only finalized words are emitted (unfinalized tail is
   * discarded); the pending phrase ambiguity resolves at this boundary and
   * all remaining safe text/masks are appended. Segment boundaries are
   * phrase barriers. Ending an unknown or already-ended segment is a no-op,
   * so whole-segment resends never duplicate text.
   *
   * @param {string} [segmentId]
   */
  endSegment(segmentId) {
    if (!this.active || (segmentId !== undefined && segmentId !== this.active.id)) {
      return this;
    }

    const seg = this.active;
    this._flush(seg, true);
    seg.tokens = [];
    seg.cursor = 0;
    this._closed.set(seg.id, seg);
    this.active = null;
    return this;
  }

  /** Finish the whole session (ends the active segment if any). */
  finish() {
    return this.endSegment();
  }

  /** Return everything appended since the previous drain and clear it. */
  drain() {
    const text = this._out.join('');
    this._out.length = 0;
    return text;
  }

  /** Full text emitted during this session (including already drained text). */
  get emittedText() {
    return this._history.join('');
  }

  /** Drop buffered output and session state; a new session starts. */
  reset() {
    this.active = null;
    this._closed.clear();
    this._out.length = 0;
    this._history.length = 0;
    this._hasEmitted = false;
    this.maskCount = 0;
    this.appendedPieceCount = 0;
    return this;
  }

  // ---------------------------------------------------------------- internals

  _ensureSegment(segmentId) {
    if (this.active) {
      if (this.active.id === segmentId) return this.active;
      // A new segment implicitly closes the previous one.
      this.endSegment(this.active.id);
    }
    this.active = {
      id: segmentId,
      words: [], // full current word list
      finalizedCount: 0, // number of frozen words
      tokens: [], // committed words not yet decided
      cursor: 0, // first undecided index in tokens
    };
    return this.active;
  }

  _applySnapshot(seg, words, finalizedCount) {
    if (finalizedCount < seg.finalizedCount) {
      throw new Error(
        `finalizedCount cannot regress (${seg.finalizedCount} -> ${finalizedCount})`,
      );
    }
    if (words.length < seg.finalizedCount) {
      throw new Error('snapshot is missing already finalized words');
    }
    for (let i = 0; i < seg.finalizedCount; i += 1) {
      if (words[i] !== seg.words[i]) {
        throw new Error(
          `finalized word at index ${i} changed: "${seg.words[i]}" -> "${words[i]}"`,
        );
      }
    }
    seg.words = words;
    this._freezeTo(seg, finalizedCount);
  }

  /**
   * Resend for an already closed segment: dedupe, never emit twice. The
   * frozen prefix must be unchanged and may not grow; a shorter provisional
   * tail is fine because it was never emitted.
   */
  _resendClosed(seg, words, finalizedCount) {
    if (words.length < seg.finalizedCount) {
      throw new Error('resend is missing already finalized words');
    }
    if (finalizedCount > seg.finalizedCount) {
      throw new Error(
        'segment already ended; start a new segment instead of extending it',
      );
    }
    for (let i = 0; i < seg.finalizedCount; i += 1) {
      if (words[i] !== seg.words[i]) {
        throw new Error(
          `ended segment word at index ${i} changed: "${seg.words[i]}" -> "${words[i]}"`,
        );
      }
    }
    return this;
  }

  _freezeTo(seg, count) {
    if (count < seg.finalizedCount) {
      throw new Error('finalization cannot regress');
    }
    if (count > seg.words.length) {
      throw new Error(`cannot finalize ${count} words from ${seg.words.length}`);
    }
    if (count === seg.finalizedCount) return;

    for (let i = seg.finalizedCount; i < count; i += 1) {
      seg.tokens.push(seg.words[i]);
    }
    seg.finalizedCount = count;
  }

  _flush(seg, barrier) {
    const tokens = seg.tokens;
    const n = tokens.length;
    let plainStart = seg.cursor;
    let i = seg.cursor;

    while (i < n) {
      const status = this._status(tokens, i, barrier);

      if (status.kind === 'none') {
        i += 1;
        continue;
      }
      if (status.kind === 'open') {
        this._emitPlain(tokens, plainStart, i);
        seg.cursor = i;
        this._trim(seg);
        return;
      }

      // A complete hit starting at i. Merge every overlapping hit.
      let end = i + status.length;
      let blocked = false;
      let j = i + 1;
      while (j < end) {
        const inner = this._status(tokens, j, barrier);
        if (inner.kind === 'open') {
          blocked = true;
          break;
        }
        if (inner.kind === 'hit' && j + inner.length > end) {
          end = j + inner.length;
        }
        j += 1;
      }
      if (blocked) {
        // The mask's extent depends on a future word: hold from i.
        this._emitPlain(tokens, plainStart, i);
        seg.cursor = i;
        this._trim(seg);
        return;
      }

      this._emitPlain(tokens, plainStart, i);
      this._emitMask();
      seg.cursor = end;
      plainStart = end;
      i = end;
    }

    this._emitPlain(tokens, plainStart, n);
    seg.cursor = n;
    this._trim(seg);
  }

  _trim(seg) {
    if (seg.cursor > 0) {
      seg.tokens = seg.tokens.slice(seg.cursor);
      seg.cursor = 0;
    }
  }

  /**
   * Classify a start position against all phrase patterns.
   *
   * none  - no pattern has a prefix starting here.
   * hit   - a complete phrase starts here and, given the available tokens,
   *         cannot be extended; `length` is the longest settled end.
   * open  - the suffix from here is a viable pattern prefix that a future
   *         token could extend (or could turn into a longer overlapping
   *         hit).
   *
   * At a segment barrier (`barrier === true`) future tokens are impossible,
   * so an open prefix simply resolves to its longest complete hit (or none).
   */
  _status(tokens, start, barrier) {
    const available = tokens.length - start;
    let maxEnd = 0;
    let open = false;

    for (const pattern of this.patterns) {
      let states = pattern.closure([0]);
      for (let consumed = 1; consumed <= available; consumed += 1) {
        const token = normalizeToken(tokens[start + consumed - 1], this.caseSensitive);
        const next = new Set();
        for (const state of states) {
          if (
            state < pattern.entries.length &&
            pattern.matchText[state] === token
          ) {
            next.add(state + 1);
          }
        }
        states = pattern.closure(next);
        if (states.has(pattern.entries.length)) {
          maxEnd = Math.max(maxEnd, consumed);
        }
        if (states.size === 0) break;
      }

      // A non-terminal state left at the frontier means a future token could
      // continue this phrase prefix.
      for (const state of states) {
        if (state < pattern.entries.length) {
          open = true;
          break;
        }
      }
    }

    if (open && !barrier) return { kind: 'open' };
    if (maxEnd > 0) return { kind: 'hit', length: maxEnd };
    return { kind: 'none' };
  }

  _emitPlain(tokens, from, to) {
    if (from >= to) return;
    let chunk = '';
    for (let i = from; i < to; i += 1) {
      if (this._hasEmitted) chunk += this.separator;
      chunk += tokens[i];
      this._hasEmitted = true;
    }
    this._appendChunk(chunk);
  }

  _emitMask() {
    let chunk = '';
    if (this._hasEmitted) chunk += this.separator;
    chunk += this.mask;
    this._hasEmitted = true;
    this.maskCount += 1;
    this._appendChunk(chunk);
  }

  _appendChunk(chunk) {
    if (!chunk) return;
    this._out.push(chunk);
    this._history.push(chunk);
    this.appendedPieceCount += 1;
    if (this.onAppend) this.onAppend(chunk);
  }
}

// ------------------------------------------------------------------- parsing

function normalizeToken(token, caseSensitive) {
  return caseSensitive ? token : token.toLowerCase();
}

function normalizeWords(words) {
  if (!Array.isArray(words)) throw new TypeError('words must be an array');
  return words.map((word, index) => normalizeWord(word, `words[${index}]`));
}

function normalizeWord(word, label) {
  const text =
    typeof word === 'string'
      ? word
      : word && typeof word === 'object' && typeof word.text === 'string'
        ? word.text
        : undefined;
  if (typeof text !== 'string' || text.length === 0) {
    throw new TypeError(`${label} must be a non-empty string or {text:string}`);
  }
  return text;
}

function assertCount(count, max, label) {
  if (!Number.isInteger(count) || count < 0 || count > max) {
    throw new TypeError(`${label} must be an integer in [0, ${max}]`);
  }
}

function extractPhraseEntries(spec) {
  if (typeof spec === 'string') return [spec];
  if (Array.isArray(spec)) return spec;
  if (spec && typeof spec === 'object') {
    if (Array.isArray(spec.tokens)) return spec.tokens;
    if (Array.isArray(spec.words)) return spec.words;
  }
  throw new TypeError(
    'each phrase must be a string, an array of entries, or {words|tokens: []}',
  );
}

function buildPattern(spec, index, caseSensitive) {
  const rawEntries = extractPhraseEntries(spec);
  if (rawEntries.length === 0) {
    throw new TypeError(`phrase at index ${index} must contain at least one word`);
  }

  const entries = rawEntries.map((entry, entryIndex) => {
    const label = `phrases[${index}][${entryIndex}]`;
    if (typeof entry === 'string') {
      return { text: normalizeWord(entry, label), optional: false };
    }
    if (!entry || typeof entry !== 'object') {
      throw new TypeError(`${label} must be a string or an entry object`);
    }

    let text;
    let optional;
    if (typeof entry.optional === 'string') {
      // Shorthand: {optional: 'word'} declares the word itself.
      text = entry.optional;
      optional = true;
    } else {
      if (entry.optional !== undefined && typeof entry.optional !== 'boolean') {
        throw new TypeError(`${label}.optional must be a string or boolean`);
      }
      text = entry.word ?? entry.text;
      optional = entry.optional === true;
    }
    if (typeof text !== 'string' || text.length === 0) {
      throw new TypeError(`${label} must name a non-empty word`);
    }
    return { text, optional };
  });

  const matchText = entries.map((entry) =>
    caseSensitive ? entry.text : entry.text.toLowerCase(),
  );

  return {
    entries,
    matchText,
    closure(states) {
      const set = new Set(states);
      let changed = true;
      while (changed) {
        changed = false;
        for (const state of [...set]) {
          if (
            state < entries.length &&
            entries[state].optional &&
            !set.has(state + 1)
          ) {
            set.add(state + 1);
            changed = true;
          }
        }
      }
      return set;
    },
  };
}

export { DEFAULT_MASK, DEFAULT_SEGMENT_ID };
export default CaptionRedactor;
