// PreviewSession
// -------------
// Each preview window owns its own dedicated MessageChannel. Only the window
// that switches drafts ("left / 校样窗") re-creates its channel on every
// commit. The other window ("right / 校对窗") keeps its channel for its whole
// life, so its ordered traffic is never disturbed by the left window.
//
// Guarantees implemented here:
//   1. On commit, the previous port is retired by removing its listener AND
//      closing both ends. Messages already queued on it are dropped by the
//      platform and can never reach the new handler.
//   2. Even if a message does reach the handler, it must carry the *current*
//      draft's public number and the current draft id; otherwise it is
//      rejected. This is the public-number guard.
//   3. Sequence numbers must arrive in order starting at 0 for each draft.
//   4. Only the current draft is retained. Retired public numbers are revoked
//      (kept only as opaque strings, never their payloads).

const MAX_EXCERPT = 80;
const MAX_KIND = 16;
const MAX_DRAFT_ID = 64;
const MAX_PUBLIC_NUMBER = 64;

function defaultChannelFactory() {
  if (typeof MessageChannel !== 'function') {
    throw new Error('MessageChannel is unavailable in this environment');
  }
  return new MessageChannel();
}

function requireShortString(value, field, max) {
  if (typeof value !== 'string' || value.length === 0 || value.length > max) {
    throw new TypeError(`${field} must be a non-empty string of at most ${max} chars`);
  }
  return value;
}

// Defensive data minimisation: only whitelisted fields survive, and free-text
// annotations are truncated before they are retained.
function sanitizeAnnotation(raw) {
  return {
    seq: raw.seq,
    kind: typeof raw.kind === 'string' ? raw.kind.slice(0, MAX_KIND) : 'note',
    excerpt: typeof raw.text === 'string' ? raw.text.slice(0, MAX_EXCERPT) : '',
  };
}

export class PreviewSession {
  #factory;
  #closeOnRetire;
  #epoch = 0;
  #current = null;
  #listeners = new Set();
  #retiredPublicNumbers = new Set();
  #stats = {
    commits: 0,
    retired: 0,
    delivered: 0,
    staleArrivals: 0,
    staleRejected: 0,
    epochMismatch: 0,
    orderErrors: 0,
    nonObjectMessages: 0,
  };

  constructor({ label = 'preview', channelFactory = defaultChannelFactory, closeOnRetire = true } = {}) {
    this.label = label;
    this.#factory = channelFactory;
    this.#closeOnRetire = closeOnRetire;
  }

  // Commits a draft and returns the *sending* end of the freshly dedicated
  // channel. The caller (the draft window) holds that end for its lifetime.
  commit({ draftId, publicNumber }) {
    requireShortString(draftId, 'draftId', MAX_DRAFT_ID);
    requireShortString(publicNumber, 'publicNumber', MAX_PUBLIC_NUMBER);

    if (this.#current && this.#current.publicNumber === publicNumber) {
      throw new Error(`public number already live: ${publicNumber}`);
    }
    if (this.#retiredPublicNumbers.has(publicNumber)) {
      throw new Error(`public number was revoked: ${publicNumber}`);
    }

    this.#retireCurrent();

    this.#epoch += 1;
    const epoch = this.#epoch;
    const channel = this.#factory();
    const consumer = channel.port1;
    const producer = channel.port2;
    const draft = { draftId, publicNumber };

    const listener = (event) => this.#handle(epoch, draft, event.data);
    consumer.addEventListener('message', listener);
    // MessagePorts created through the constructor start implicitly in
    // browsers, but addEventListener requires an explicit start().
    if (typeof consumer.start === 'function') consumer.start();

    this.#current = { ...draft, consumer, producer, listener, annotations: [] };
    this.#stats.commits += 1;
    this.#notify();
    return producer;
  }

  #retireCurrent() {
    const current = this.#current;
    if (!current) return;

    current.consumer.removeEventListener('message', current.listener);
    if (this.#closeOnRetire) {
      // Closing is what actually drops the already-queued stale annotations.
      try { current.consumer.close(); } catch { /* already closed */ }
      try { current.producer.close(); } catch { /* already closed */ }
    }

    this.#retiredPublicNumbers.add(current.publicNumber);
    this.#current = null;
    this.#stats.retired += 1;
  }

  #handle(epoch, draft, raw) {
    // A stale listener that somehow still fires is rejected by epoch + draft.
    if (epoch !== this.#epoch || !this.#current || this.#current.draftId !== draft.draftId) {
      this.#stats.epochMismatch += 1;
      this.#stats.staleRejected += 1;
      return;
    }

    if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
      this.#stats.nonObjectMessages += 1;
      this.#stats.staleRejected += 1;
      return;
    }

    // Public-number guard: the external preview may only read the new draft's
    // public number. A message bearing any other number is a stale annotation.
    if (raw.publicNumber !== this.#current.publicNumber) {
      this.#stats.staleArrivals += 1;
      this.#stats.staleRejected += 1;
      this.#notify();
      return;
    }

    const expectedSeq = this.#current.annotations.length;
    if (!Number.isInteger(raw.seq) || raw.seq !== expectedSeq) {
      this.#stats.orderErrors += 1;
      this.#notify();
      return;
    }

    this.#current.annotations.push(sanitizeAnnotation(raw));
    this.#stats.delivered += 1;
    this.#notify();
  }

  onUpdate(listener) {
    this.#listeners.add(listener);
    return () => this.#listeners.delete(listener);
  }

  #notify() {
    if (this.#listeners.size === 0) return;
    const snapshot = this.snapshot();
    for (const listener of this.#listeners) {
      try { listener(snapshot); } catch { /* observer errors must not break delivery */ }
    }
  }

  get publicNumber() {
    return this.#current ? this.#current.publicNumber : null;
  }

  get draftId() {
    return this.#current ? this.#current.draftId : null;
  }

  get annotations() {
    return this.#current ? this.#current.annotations.slice() : [];
  }

  get stats() {
    return { ...this.#stats, retainedDrafts: this.#current ? 1 : 0, livePorts: this.#current ? 2 : 0 };
  }

  isLivePublicNumber(publicNumber) {
    return Boolean(this.#current) && this.#current.publicNumber === publicNumber;
  }

  isRevoked(publicNumber) {
    return this.#retiredPublicNumbers.has(publicNumber) && !this.isLivePublicNumber(publicNumber);
  }

  snapshot() {
    return {
      label: this.label,
      draftId: this.draftId,
      publicNumber: this.publicNumber,
      annotations: this.annotations,
      stats: this.stats,
    };
  }

  close() {
    this.#retireCurrent();
    this.#listeners.clear();
  }
}

// The only surface the external preview is allowed to touch. It deliberately
// exposes no annotation payloads at all: just the current draft's public
// number.
export class PublicPreview {
  #session;

  constructor(session) {
    this.#session = session;
  }

  read() {
    return { publicNumber: this.#session.publicNumber };
  }

  readByPublicNumber(publicNumber) {
    return this.#session.isLivePublicNumber(publicNumber) ? { publicNumber } : null;
  }
}
