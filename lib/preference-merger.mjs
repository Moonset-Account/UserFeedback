'use strict';

/**
 * Causally-consistent consent preference merger.
 *
 * An event describes a user's collection decision for one purpose on one
 * account, made on one device.  Events carry a per-device sequence number and
 * a vector clock ("seen") of every event the device had observed when the
 * decision was made.
 *
 * Rules implemented here:
 *
 *  1. Collection is OFF unless an event explicitly allows it.
 *  2. Events whose vector clock references events that have not been received
 *     yet are suspended until every referenced predecessor has arrived.
 *  3. Decisions are merged per (account, purpose).  A purpose is enabled only
 *     when some "allow" causally dominates every effective "deny"; an allow
 *     and a deny that are causally parallel therefore resolve to a deny.
 *  4. A new allow must cover every still-effective deny it already knows
 *     about (and every other effective deny) before collection resumes.
 *  5. When a product upgrade splits a purpose, old allows never extend to the
 *     new purposes.  Old denies apply to the new purposes through the
 *     inheritance table (transitive closure included).
 *  6. Reordering, splitting into batches or re-submitting the same events
 *     never changes the resulting switch state or the decision basis.
 */

const ALLOW = 'allow';
const DENY = 'deny';
const DECISIONS = new Set([ALLOW, DENY]);

// ---------------------------------------------------------------------------
// Small pure helpers (also exported for direct unit testing).
// ---------------------------------------------------------------------------

/**
 * Compare two vector clocks.
 *
 * @returns {-1|0|1} -1 iff `a` happened-before `b` (a <= b and a != b),
 *   1 iff `b` happened-before `a`, 0 when equal or causally parallel.
 */
function compareClocks(a, b) {
  let aLess = false;
  let bLess = false;
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const key of keys) {
    const av = a[key] ?? 0;
    const bv = b[key] ?? 0;
    if (av < bv) aLess = true;
    else if (av > bv) bLess = true;
  }
  if (aLess && !bLess) return -1;
  if (bLess && !aLess) return 1;
  return 0;
}

/** True when every entry of `a` is <= the matching entry of `b`. */
function clockLE(a, b) {
  for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
    if ((a[key] ?? 0) > (b[key] ?? 0)) return false;
  }
  return true;
}

/**
 * Effective vector clock of an event.  `seen` lists observed events only;
 * the event's own (device, seq) tick is folded in so that two empty-history
 * events on different devices compare as concurrent instead of ordered.
 */
function effectiveClock(ev) {
  return { ...ev.seen, [ev.device]: Math.max(ev.seen[ev.device] ?? 0, ev.seq) };
}

/** Deterministic total order over events (tie-breaker only). */
function compareEvents(x, y) {
  const byAccount = x.account.localeCompare(y.account);
  if (byAccount !== 0) return byAccount;
  const byDevice = x.device.localeCompare(y.device);
  if (byDevice !== 0) return byDevice;
  if (x.seq !== y.seq) return x.seq - y.seq;
  const byPurpose = x.purpose.localeCompare(y.purpose);
  if (byPurpose !== 0) return byPurpose;
  return x.decision.localeCompare(y.decision);
}

/** Stable event id string used for basis lists and duplicates. */
function eventKey(ev) {
  return `${ev.account}\u0000${ev.device}\u0000${ev.seq}`;
}

/**
 * Expand a `{ oldPurpose: [newPurposes...] }` inheritance table to its
 * transitive closure.  Cycles are tolerated: each purpose ends up mapped to
 * every reachable descendant (it never inherits from itself).
 */
function buildInheritanceClosure(table) {
  const closure = new Map();
  const nodes = new Set([
    ...Object.keys(table),
    ...Object.values(table).flat(),
  ]);
  for (const node of nodes) {
    const descendants = new Set();
    const stack = [...(table[node] ?? [])];
    while (stack.length > 0) {
      const current = stack.pop();
      if (current === node || descendants.has(current)) continue;
      descendants.add(current);
      for (const next of table[current] ?? []) {
        if (!descendants.has(next) && next !== node) stack.push(next);
      }
    }
    closure.set(node, [...descendants].sort());
  }
  return closure;
}

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------

function validateEvent(input) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw new TypeError('event must be a plain object');
  }
  const { account, purpose, decision, device, seq, seen } = input;
  if (typeof account !== 'string' || account.length === 0) {
    throw new TypeError('event.account must be a non-empty string');
  }
  if (typeof purpose !== 'string' || purpose.length === 0) {
    throw new TypeError('event.purpose must be a non-empty string');
  }
  if (!DECISIONS.has(decision)) {
    throw new TypeError("event.decision must be 'allow' or 'deny'");
  }
  if (typeof device !== 'string' || device.length === 0) {
    throw new TypeError('event.device must be a non-empty string');
  }
  if (!Number.isInteger(seq) || seq <= 0) {
    throw new TypeError('event.seq must be a positive integer');
  }
  if (seen === null || typeof seen !== 'object' || Array.isArray(seen)) {
    throw new TypeError('event.seen must be an object of device -> max seq');
  }
  for (const [dev, value] of Object.entries(seen)) {
    if (typeof dev !== 'string' || dev.length === 0) {
      throw new TypeError('event.seen keys must be non-empty device ids');
    }
    if (!Number.isInteger(value) || value <= 0) {
      throw new TypeError('event.seen values must be positive integers');
    }
  }
  // The event's own (device, seq) must be consistent with its vector clock.
  const ownSeen = seen[device] ?? 0;
  if (ownSeen > seq) {
    throw new TypeError(
      `event.seen[${device}] (${ownSeen}) cannot exceed event.seq (${seq})`,
    );
  }
}

function validateInheritance(table) {
  if (table === null || typeof table !== 'object' || Array.isArray(table)) {
    throw new TypeError('inheritance must be an object mapping purpose -> string[]');
  }
  for (const [purpose, targets] of Object.entries(table)) {
    if (typeof purpose !== 'string' || purpose.length === 0) {
      throw new TypeError('inheritance keys must be non-empty purpose strings');
    }
    if (!Array.isArray(targets) || targets.some((t) => typeof t !== 'string' || t.length === 0)) {
      throw new TypeError(`inheritance['${purpose}'] must be an array of purpose strings`);
    }
  }
}

// ---------------------------------------------------------------------------
// Merger
// ---------------------------------------------------------------------------

class PreferenceMerger {
  /**
   * @param {object} [options]
   * @param {Record<string, string[]>} [options.inheritance]
   *   Purpose split table: `{ oldPurpose: ['newPurposeA', 'newPurposeB'] }`.
   *   Old denies propagate to the listed purposes (and transitively); old
   *   allows never propagate.
   */
  constructor(options = {}) {
    const { inheritance = {} } = options ?? {};
    validateInheritance(inheritance);
    this._inheritance = buildInheritanceClosure(inheritance);
    /** @type {Map<string, Map<string, object>>} account -> key -> event */
    this._delivered = new Map();
    /** @type {Map<string, Map<string, object>>} account -> key -> event */
    this._suspended = new Map();
  }

  // -- ingestion -----------------------------------------------------------

  /**
   * Submit one event.
   *
   * @returns {{status: 'delivered'|'suspended'|'duplicate', event: object}}
   */
  ingest(event) {
    validateEvent(event);
    const account = event.account;
    const key = eventKey(event);

    if (!this._delivered.has(account)) this._delivered.set(account, new Map());
    if (!this._suspended.has(account)) this._suspended.set(account, new Map());

    const existing = this._delivered.get(account).get(key)
      ?? this._suspended.get(account).get(key);
    if (existing !== undefined) {
      if (!this._sameEvent(existing, event)) {
        throw new TypeError(
          `conflicting event for ${key}: same (device, seq) but different content`,
        );
      }
      return {
        status: this._delivered.get(account).has(key) ? 'duplicate' : 'suspended',
        event: existing,
      };
    }

    const stored = { ...event, seen: { ...event.seen } };
    const missing = this._missingPredecessors(stored);
    if (missing.length > 0) {
      stored._missing = missing;
      this._suspended.get(account).set(key, stored);
      return { status: 'suspended', event: stored };
    }

    this._delivered.get(account).set(key, stored);
    this._pump(account);
    return { status: 'delivered', event: stored };
  }

  /**
   * Submit many events at once.  Order inside the batch does not matter;
   * the pump keeps retrying suspended events until no more progress is
   * possible.
   */
  ingestBatch(events) {
    if (!Array.isArray(events)) {
      throw new TypeError('ingestBatch expects an array of events');
    }
    const summary = { delivered: 0, suspended: 0, duplicate: 0 };
    // Deterministic insertion order; final state is independent of it anyway.
    const ordered = [...events].sort(compareEvents);
    for (const ev of ordered) {
      const result = this.ingest(ev);
      summary[result.status] += 1;
    }
    return summary;
  }

  /** Events still waiting on a referenced predecessor for one account. */
  getSuspended(account) {
    const map = this._suspended.get(account);
    if (!map) return [];
    return [...map.values()]
      .sort(compareEvents)
      .map((ev) => ({
        account: ev.account,
        purpose: ev.purpose,
        decision: ev.decision,
        device: ev.device,
        seq: ev.seq,
        seen: { ...ev.seen },
        missing: [...this._missingPredecessors(ev)].sort(),
      }));
  }

  // -- queries -------------------------------------------------------------

  /** Every purpose with at least one delivered event for the account. */
  listPurposes(account) {
    const set = new Set();
    for (const ev of this._delivered.get(account)?.values() ?? []) {
      set.add(ev.purpose);
    }
    for (const descendants of this._inheritance.values()) {
      for (const purpose of descendants) set.add(purpose);
    }
    return [...set].sort();
  }

  /**
   * Resolve the collection switch for one (account, purpose).
   *
   * @returns {{
   *   account: string, purpose: string, enabled: boolean,
   *   allows: string[], denies: string[],
   *   inheritedDenies: Array<{id: string, fromPurpose: string}>,
   *   winner: string|null, basis: string[], suspendedCount: number,
   * }}
   */
  getState(account, purpose) {
    const allows = [];
    const denies = [];
    const inheritedDenies = [];

    for (const ev of this._delivered.get(account)?.values() ?? []) {
      if (ev.purpose === purpose) {
        (ev.decision === ALLOW ? allows : denies).push(ev);
      } else if (ev.decision === DENY && this._inherits(purpose, ev.purpose)) {
        // Old-purpose deny inherited by the split-out purpose.
        inheritedDenies.push({ event: ev, fromPurpose: ev.purpose });
      }
    }

    const allDenies = [...denies, ...inheritedDenies.map((entry) => entry.event)];

    let winner = null;
    for (const candidate of allows) {
      const candidateClock = effectiveClock(candidate);
      // The allow covers a deny only under strict happened-before: the
      // deny's effective vector clock must be strictly less than the
      // allow's.  Equal/incomparable clocks are concurrent, and a parallel
      // deny keeps collection off.
      const coversAll = allDenies.every(
        (deny) => compareClocks(effectiveClock(deny), candidateClock) === -1,
      );
      if (coversAll) {
        if (winner === null || compareEvents(candidate, winner) < 0) {
          winner = candidate;
        }
      }
    }

    const basis = [
      ...allows.map((ev) => eventKey(ev)),
      ...allDenies.map((ev) => eventKey(ev)),
    ].sort();

    return {
      account,
      purpose,
      enabled: winner !== null,
      allows: allows.map(eventKey).sort(),
      denies: denies.map(eventKey).sort(),
      inheritedDenies: inheritedDenies
        .map((entry) => ({ id: eventKey(entry.event), fromPurpose: entry.fromPurpose }))
        .sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)),
      winner: winner ? eventKey(winner) : null,
      basis,
      suspendedCount: this._suspended.get(account)?.size ?? 0,
    };
  }

  /** Snapshot every purpose the merger knows about for one account. */
  getAccountState(account) {
    return this.listPurposes(account).map((purpose) => this.getState(account, purpose));
  }

  // -- snapshots -----------------------------------------------------------

  toJSON() {
    const serialize = (map) => [...map.entries()].map(([account, events]) => [
      account,
      [...events.entries()].map(([key, ev]) => [key, this._publicEvent(ev)]),
    ]);
    return {
      version: 1,
      inheritance: [...this._inheritance.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)),
      delivered: serialize(this._delivered),
      suspended: serialize(this._suspended),
    };
  }

  static fromJSON(snapshot) {
    if (snapshot?.version !== 1) {
      throw new TypeError('unsupported snapshot version');
    }
    const reverseTable = {};
    for (const [purpose, targets] of snapshot.inheritance) {
      reverseTable[purpose] = targets;
    }
    const merger = new PreferenceMerger({ inheritance: reverseTable });
    const hydrate = (data, target) => {
      for (const [account, entries] of data) {
        const map = new Map();
        for (const [key, ev] of entries) {
          map.set(key, { ...ev, seen: { ...ev.seen } });
        }
        target.set(account, map);
      }
    };
    hydrate(snapshot.delivered, merger._delivered);
    hydrate(snapshot.suspended, merger._suspended);
    return merger;
  }

  // -- internals -----------------------------------------------------------

  _inherits(purpose, oldPurpose) {
    return (this._inheritance.get(oldPurpose) ?? []).includes(purpose);
  }

  _publicEvent(ev) {
    const copy = { ...ev };
    delete copy._missing;
    return copy;
  }

  _sameEvent(a, b) {
    return a.account === b.account
      && a.purpose === b.purpose
      && a.decision === b.decision
      && a.device === b.device
      && a.seq === b.seq
      && compareClocks(a.seen, b.seen) === 0
      && Object.keys(a.seen).length === Object.keys(b.seen).length;
  }

  /**
   * Every (device, seq) pair referenced by the event's vector clock that no
   * delivered event for this account covers yet.  A predecessor at sequence
   * `n` is satisfied when any delivered event from that device has seq >= n
   * (device sequences are contiguous per the vector-clock contract).
   */
  _missingPredecessors(event) {
    const delivered = this._delivered.get(event.account);
    const maxDelivered = new Map();
    if (delivered) {
      for (const ev of delivered.values()) {
        maxDelivered.set(ev.device, Math.max(maxDelivered.get(ev.device) ?? 0, ev.seq));
      }
    }
    const missing = [];
    for (const [device, seq] of Object.entries(event.seen)) {
      if ((maxDelivered.get(device) ?? 0) < seq) {
        for (let n = (maxDelivered.get(device) ?? 0) + 1; n <= seq; n += 1) {
          missing.push(`${device}#${n}`);
        }
      }
    }
    return missing;
  }

  /** Move suspended events whose predecessors have now arrived. */
  _pump(account) {
    const suspended = this._suspended.get(account);
    if (!suspended || suspended.size === 0) return;
    let progressed = true;
    while (progressed) {
      progressed = false;
      for (const [key, ev] of [...suspended.entries()].sort((a, b) => compareEvents(a[1], b[1]))) {
        const missing = this._missingPredecessors(ev);
        if (missing.length === 0) {
          delete ev._missing;
          suspended.delete(key);
          this._delivered.get(account).set(key, ev);
          progressed = true;
        } else {
          ev._missing = missing;
        }
      }
    }
  }
}

export {
  PreferenceMerger,
  compareClocks,
  clockLE,
  effectiveClock,
  buildInheritanceClosure,
  eventKey,
};
