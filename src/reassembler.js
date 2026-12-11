/**
 * Per-batch resequencing core.
 *
 * Model
 * -----
 * A source emits signed receipt messages. Each message carries a batch id, a
 * per-batch sequence number starting at 0, and a body. Two batches from the
 * same source interleave arbitrarily. A reconnect re-sends (number, body)
 * pairs that were already sent. Within one batch a number maps to exactly one
 * body; the same number in a different batch is an independent message.
 *
 * Reviewer rule
 * -------------
 * An external reviewer may only read the contiguous prefix of each batch,
 * starting at 0. A message ahead of the next missing number is buffered but
 * never published before the gap is filled (0 can be shown while 1 is missing;
 * a 2 that arrived first must wait for 1). A gap in one batch never stalls
 * another batch.
 *
 * Memory rule
 * -----------
 * Confirmed bodies are handed to the downstream sink, which owns them. The
 * page buffer keeps a full body only for a distinct buffered (batch, number)
 * slot that still waits behind a gap, so the retained count is at most the
 * number of distinct gapped messages. Re-delivery of a buffered or published
 * number reuses or bypasses that slot and never raises the count. To catch a
 * same-number/different-body violation on already published numbers we keep a
 * bounded window of body fingerprints (metadata only, never the body).
 */

const FNV_OFFSET = 0x811c9dc5;
const FNV_PRIME = 0x01000193;
const SECOND_SEED = 0x9e3779b9;

function hash32(text, seed) {
  let h = seed >>> 0;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, FNV_PRIME);
  }
  return h >>> 0;
}

/** Compact fingerprint: metadata only, never the body itself. */
export function fingerprint(body) {
  return `${hash32(body, FNV_OFFSET).toString(16)}.${hash32(body, SECOND_SEED).toString(16)}.${body.length}`;
}

export const STATUS = Object.freeze({
  PUBLISHED: 'published',
  BUFFERED: 'buffered',
  DUPLICATE: 'duplicate',
  BODY_MISMATCH: 'rejected:body-mismatch',
  INVALID: 'rejected:invalid',
  OVERFLOW: 'rejected:buffer-overflow',
});

export const DEFAULTS = Object.freeze({
  maxPendingPerBatch: 4096,
  // Bounded metadata window for published-number fingerprints. Infinity keeps
  // full-history same-number/different-body detection; fingerprints are a few
  // bytes each and are NOT retained bodies.
  digestWindow: Infinity,
});

function isBatchId(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function isIndex(value) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

function isBody(value) {
  return typeof value === 'string' && value.length > 0;
}

class Batch {
  constructor(id, options) {
    this.id = id;
    this.next = 0; // first number the reviewer has not published yet
    this.maxSeen = -1; // highest number ever accepted for this batch
    this.pending = new Map(); // number -> { body, fp }  (the page buffer)
    this.digests = new Map(); // recently published number -> fingerprint
    this.digestWindow = options.digestWindow;
    this.maxPending = options.maxPendingPerBatch;
    this.publishedCount = 0;
  }

  rememberDigest(index, fp) {
    this.digests.set(index, fp);
    const stale = index - this.digestWindow;
    if (Number.isFinite(this.digestWindow) && stale >= 0) this.digests.delete(stale);
  }
}

export class Reassembler {
  /**
   * @param {object} [options]
   * @param {(record: {batch, index, body, seq}) => void} [options.sink]
   *   Downstream consumer. It takes ownership of every published body. When
   *   omitted, published bodies are counted and dropped.
   */
  constructor(options = {}) {
    this.options = { ...DEFAULTS, ...options };
    this.sink = typeof options.sink === 'function' ? options.sink : null;
    this.ownsBodies = !!this.sink; // downstream told whether it wants bodies
    this.batches = new Map();
    this.seq = 0;
    this.peakRetained = 0;
    this.totals = {
      deliveries: 0, // every call, including malformed input
      accepted: 0,
      duplicates: 0,
      violations: 0,
      rejectedInvalid: 0,
      rejectedOverflow: 0,
      published: 0,
    };
  }

  channel(id) {
    let batch = this.batches.get(id);
    if (!batch) {
      batch = new Batch(id, this.options);
      this.batches.set(id, batch);
    }
    return batch;
  }

  /** Deliver {batch, index, body} as one object. */
  deliverMessage(message) {
    if (!message || typeof message !== 'object') {
      this.totals.deliveries += 1;
      this.totals.rejectedInvalid += 1;
      return { status: STATUS.INVALID, batch: null, index: null, reason: 'not an object' };
    }
    return this.deliver(message.batch, message.index, message.body);
  }

  /**
   * Deliver one message. Returns a receipt. Never throws on malformed input;
   * malformed deliveries are counted as rejected, not accepted.
   */
  deliver(batchId, index, body) {
    this.totals.deliveries += 1;

    if (!isBatchId(batchId) || !isIndex(index) || !isBody(body)) {
      this.totals.rejectedInvalid += 1;
      return {
        status: STATUS.INVALID,
        batch: batchId ?? null,
        index: index ?? null,
        reason: 'batch must be a non-empty string, number a non-negative safe integer, body a non-empty string',
      };
    }

    const batch = this.channel(batchId);
    this.totals.accepted += 1;
    if (index > batch.maxSeen) batch.maxSeen = index;

    const fp = fingerprint(body);

    // Inside the already-published prefix: reconnect re-send or a violation.
    if (index < batch.next) {
      const known = batch.digests.get(index);
      if (known !== undefined && known !== fp) {
        this.totals.violations += 1;
        return {
          status: STATUS.BODY_MISMATCH,
          batch: batchId,
          index,
          reason: 'body differs from the body already published for this number',
        };
      }
      this.totals.duplicates += 1;
      return {
        status: STATUS.DUPLICATE,
        batch: batchId,
        index,
        published: [],
      };
    }

    // A slot for this number is already buffered behind a gap.
    const buffered = batch.pending.get(index);
    if (buffered) {
      if (buffered.fp !== fp) {
        this.totals.violations += 1;
        return {
          status: STATUS.BODY_MISMATCH,
          batch: batchId,
          index,
          reason: 'body differs from the body already buffered for this number; original kept',
        };
      }
      this.totals.duplicates += 1;
      return {
        status: STATUS.DUPLICATE,
        batch: batchId,
        index,
        published: [],
      };
    }

    if (batch.pending.size >= batch.maxPending) {
      this.totals.rejectedOverflow += 1;
      return {
        status: STATUS.OVERFLOW,
        batch: batchId,
        index,
        reason: `pending buffer cap ${batch.maxPending} reached for batch ${batchId}`,
      };
    }

    batch.pending.set(index, { body, fp });

    const { published, publishedIndexes } = this._drain(batch);
    this._noteRetained();
    const status = publishedIndexes.includes(index) ? STATUS.PUBLISHED : STATUS.BUFFERED;

    return {
      status,
      batch: batchId,
      index,
      published: this.ownsBodies ? [] : published,
      publishedIndexes,
    };
  }

  _drain(batch) {
    const published = [];
    const publishedIndexes = [];
    while (batch.pending.has(batch.next)) {
      const entry = batch.pending.get(batch.next);
      batch.pending.delete(batch.next);
      batch.rememberDigest(batch.next, entry.fp);

      const record = {
        batch: batch.id,
        index: batch.next,
        body: this.ownsBodies ? entry.body : undefined,
        seq: this.seq,
      };
      this.seq += 1;
      batch.next += 1;
      batch.publishedCount += 1;
      this.totals.published += 1;
      published.push({ batch: batch.id, index: record.index, body: entry.body });
      publishedIndexes.push(record.index);

      if (this.sink) {
        try {
          this.sink(record);
        } catch (error) {
          // Downstream failure must not corrupt reviewer ordering.
          this.totals.sinkErrors = (this.totals.sinkErrors || 0) + 1;
          this.lastSinkError = String(error && error.message ? error.message : error);
        }
      }
    }
    return { published, publishedIndexes };
  }

  _noteRetained() {
    // Measured between messages (after drain): exactly the set of distinct
    // numbers still waiting behind a gap.
    const now = this.retainedFullBodies();
    if (now > this.peakRetained) this.peakRetained = now;
  }

  /** Full bodies the page buffer keeps right now (distinct gapped slots). */
  retainedFullBodies() {
    let total = 0;
    for (const batch of this.batches.values()) total += batch.pending.size;
    return total;
  }

  /**
   * Distinct (batch, number) messages that still wait behind a gap. This is
   * the budget for retained full bodies; measured independently of the map
   * sizes so the invariant is checked rather than assumed.
   */
  pendingDistinct() {
    const keys = new Set();
    for (const batch of this.batches.values()) {
      for (const index of batch.pending.keys()) {
        if (index > batch.next) keys.add(`${batch.id}\u0000${index}`);
      }
    }
    return keys.size;
  }

  /** Published entries for one batch, in reviewer order (contiguous from 0). */
  publishedIndexesFor(batchId) {
    const batch = this.batches.get(batchId);
    if (!batch) return [];
    return Array.from({ length: batch.publishedCount }, (_, i) => i);
  }

  snapshot() {
    const batches = [];
    for (const batch of this.batches.values()) {
      batches.push({
        id: batch.id,
        next: batch.next,
        maxSeen: batch.maxSeen,
        publishedCount: batch.publishedCount,
        pendingCount: batch.pending.size,
        pending: [...batch.pending.entries()]
          .sort((a, b) => a[0] - b[0])
          .map(([index, entry]) => ({ index, body: entry.body })),
      });
    }
    batches.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    return {
      batches,
      totals: {
        ...this.totals,
        retainedFullBodies: this.retainedFullBodies(),
        pendingDistinct: this.pendingDistinct(),
        peakRetained: this.peakRetained,
        downstreamCount: this.seq,
      },
    };
  }

  reset() {
    this.batches.clear();
    this.seq = 0;
    this.peakRetained = 0;
    for (const key of Object.keys(this.totals)) this.totals[key] = 0;
  }
}

export default Reassembler;
