import * as iv from './intervals.js';

const REASONS = Object.freeze({
  UNAUTHENTICATED: 'UNAUTHENTICATED',
  BAD_EVENT: 'BAD_EVENT',
  UNKNOWN_EVENT: 'UNKNOWN_EVENT',
  BAD_ORDER: 'BAD_ORDER',
  MUTE_ALREADY_ACTIVE: 'MUTE_ALREADY_ACTIVE',
  NO_ACTIVE_MUTE: 'NO_ACTIVE_MUTE',
  ALREADY_MEMBER: 'ALREADY_MEMBER',
  NOT_MEMBER: 'NOT_MEMBER',
  UNKNOWN_GENERATION: 'UNKNOWN_GENERATION',
  NOT_FROZEN_MEMBER: 'NOT_FROZEN_MEMBER',
  NOT_POST_JOIN_MEMBER: 'NOT_POST_JOIN_MEMBER',
  DUPLICATE_RECEIPT: 'DUPLICATE_RECEIPT',
  DUPLICATE_ACK: 'DUPLICATE_ACK',
  QUEUED_NOT_SUBSET: 'QUEUED_NOT_SUBSET',
  RECEIPT_INCONSISTENT: 'RECEIPT_INCONSISTENT',
});

// Member lifecycle states derived per generation for summaries.
const MEMBER_STATE = Object.freeze({
  CONFIRMED: 'CONFIRMED',         // receipt received, last playable range proven
  PENDING: 'PENDING',             // still reachable member, no receipt yet
  UNKNOWN_LEFT: 'UNKNOWN_LEFT',   // left after freeze without receipt
  UNKNOWN_LOST: 'UNKNOWN_LOST',   // lost contact (even if later removed) -> never proven quiet
  MUTED_ON_JOIN: 'MUTED_ON_JOIN', // joined while a mute generation was active
});

const GEN_STATUS = Object.freeze({
  ACTIVE: 'ACTIVE',
  RESUMED: 'RESUMED',
  ALL_QUIET: 'ALL_QUIET',
  PARTIAL: 'PARTIAL',
});

function reject(reason, extra) {
  return Object.assign({ accepted: false, reason }, extra || {});
}

function accept(extra) {
  return Object.assign({ accepted: true }, extra || {});
}

function isAuth(ev) {
  return ev !== null && typeof ev === 'object' && ev.auth === true;
}

// ---------------------------------------------------------------------------
// Receiver side: one gateway processing a mute.
//
// Inputs describe the gateway's frame bookkeeping at the instant it handles
// the authenticated mute:
//   received: frames that have reached the gateway (half-open intervals)
//   queued:   subset of `received` already inside the irrevocable playback
//             queue; those frames can no longer be withdrawn
//
// The gateway first discards every still-revocable frame (received \ queued),
// then reports the last range it could possibly play.
// ---------------------------------------------------------------------------
function computeGatewayReceipt(params) {
  const p = params || {};
  if (!p.gatewayId || typeof p.gatewayId !== 'string') {
    throw new TypeError('gatewayId is required');
  }
  if (!iv.isNonNegInt(p.muteAt)) throw new TypeError('muteAt must be a non-negative integer');
  if (!iv.isNonNegInt(p.now)) throw new TypeError('now must be a non-negative integer');
  if (p.now < p.muteAt) {
    const e = new Error('receipt cannot be computed before the mute frame');
    e.code = REASONS.BAD_ORDER;
    throw e;
  }
  const received = iv.normalize(Array.isArray(p.received) ? p.received : []);
  const queued = iv.normalize(Array.isArray(p.queued) ? p.queued : []);
  if (!iv.isSubset(queued, received)) {
    const e = new Error('irrevocable queue must be a subset of received frames');
    e.code = REASONS.QUEUED_NOT_SUBSET;
    throw e;
  }
  // Step 1: drop every frame still revocable at mute handling time.
  const dropped = iv.subtract(received, queued);
  // Step 2: what remains in the irrevocable queue is the last range the
  // speaker can possibly play for this audio source.
  const lastPlayable = iv.maxEnd(queued); // null: open-ended queue or empty
  const quietFrom = queued.length === 0 ? p.muteAt : (lastPlayable === null ? null : lastPlayable);
  return {
    gatewayId: p.gatewayId,
    gen: p.gen,
    muteAt: p.muteAt,
    computedAt: p.now,
    dropped,
    intervals: queued,
    lastPlayable,
    quietFrom,
  };
}

// ---------------------------------------------------------------------------
// Aggregator side: authenticated control events + per-gateway receipts.
// ---------------------------------------------------------------------------
class MuteAggregator {
  constructor() {
    this._gens = [];
    this._genById = new Map();
    this._activeGenId = null;
    this._nextGenId = 1;
    this._membership = new Map(); // id -> {active, lost, joinedAt, leftAt}
    this._lastFrame = null;
  }

  get activeGenId() { return this._activeGenId; }

  ingestAll(events) {
    if (!Array.isArray(events)) throw new TypeError('events must be an array');
    return events.map((e) => this.ingest(e));
  }

  ingest(ev) {
    if (!isAuth(ev)) return reject(REASONS.UNAUTHENTICATED);
    if (!iv.isNonNegInt(ev.at)) return reject(REASONS.BAD_EVENT, { detail: 'at' });
    this._lastFrame = ev.at;
    switch (ev.type) {
      case 'JOIN': return this._join(ev);
      case 'REMOVE': return this._remove(ev);
      case 'LOST': return this._lost(ev);
      case 'MUTE': return this._mute(ev);
      case 'RESUME': return this._resume(ev);
      case 'MUTE_RECEIPT': return this._receipt(ev);
      case 'MUTE_ACK': return this._ack(ev);
      default: return reject(REASONS.UNKNOWN_EVENT);
    }
  }

  _member(id) {
    return this._membership.get(id) || null;
  }

  _join(ev) {
    if (!ev.gatewayId || typeof ev.gatewayId !== 'string') {
      return reject(REASONS.BAD_EVENT, { detail: 'gatewayId' });
    }
    const m = this._member(ev.gatewayId);
    if (m && m.active) return reject(REASONS.ALREADY_MEMBER);
    const rec = m || {};
    rec.active = true;
    rec.lost = false;
    rec.joinedAt = ev.at;
    rec.leftAt = null;
    this._membership.set(ev.gatewayId, rec);

    if (this._activeGenId !== null) {
      const gen = this._genById.get(this._activeGenId);
      gen.postJoin.set(ev.gatewayId, {
        gatewayId: ev.gatewayId,
        joinedAt: ev.at,
        acked: false,
        ackedAt: null,
        left: false,
        lost: false,
      });
    }
    return accept({ activeGenId: this._activeGenId });
  }

  _remove(ev) {
    const m = this._member(ev.gatewayId);
    if (!m || !m.active) return reject(REASONS.NOT_MEMBER);
    m.active = false;
    m.leftAt = ev.at;

    if (this._activeGenId !== null) {
      const gen = this._genById.get(this._activeGenId);
      const f = gen.frozen.get(ev.gatewayId);
      if (f) f.leftAfter = true;
      const pj = gen.postJoin.get(ev.gatewayId);
      if (pj) pj.left = true;
    }
    return accept();
  }

  _lost(ev) {
    const m = this._member(ev.gatewayId);
    if (!m || !m.active) return reject(REASONS.NOT_MEMBER);
    m.lost = true;

    if (this._activeGenId !== null) {
      const gen = this._genById.get(this._activeGenId);
      const f = gen.frozen.get(ev.gatewayId);
      if (f) f.lostAfter = true;
      const pj = gen.postJoin.get(ev.gatewayId);
      if (pj) pj.lost = true;
    }
    return accept();
  }

  _mute(ev) {
    if (this._activeGenId !== null) return reject(REASONS.MUTE_ALREADY_ACTIVE);
    const id = this._nextGenId++;
    const frozen = new Map();
    for (const [gatewayId, m] of this._membership) {
      if (m.active) {
        frozen.set(gatewayId, {
          gatewayId,
          receipt: null,
          lostAtFreeze: m.lost === true,
          leftAfter: false,
          lostAfter: false,
        });
      }
    }
    const gen = {
      id,
      startedAt: ev.at,
      endedAt: null,
      frozen,
      postJoin: new Map(),
    };
    this._gens.push(gen);
    this._genById.set(id, gen);
    this._activeGenId = id;
    return accept({ gen: id, frozen: [...frozen.keys()] });
  }

  _resume(ev) {
    if (this._activeGenId === null) return reject(REASONS.NO_ACTIVE_MUTE);
    const gen = this._genById.get(this._activeGenId);
    if (ev.at < gen.startedAt) return reject(REASONS.BAD_ORDER);
    gen.endedAt = ev.at;
    this._activeGenId = null;
    return accept({ gen: gen.id });
  }

  _receipt(ev) {
    const gen = this._genById.get(ev.gen);
    if (!gen) return reject(REASONS.UNKNOWN_GENERATION, { gen: ev.gen });
    const f = gen.frozen.get(ev.gatewayId);
    if (!f) return reject(REASONS.NOT_FROZEN_MEMBER, { gatewayId: ev.gatewayId });
    if (f.receipt !== null) return reject(REASONS.DUPLICATE_RECEIPT);
    const r = ev.receipt || {};
    if (!Array.isArray(r.intervals)) return reject(REASONS.BAD_EVENT, { detail: 'receipt.intervals' });
    let intervals;
    try {
      intervals = iv.normalize(r.intervals);
    } catch (_e) {
      return reject(REASONS.BAD_EVENT, { detail: 'receipt.intervals' });
    }
    const lastPlayable = iv.maxEnd(intervals);
    const quietFrom = intervals.length === 0
      ? gen.startedAt
      : (lastPlayable === null ? null : lastPlayable);
    if (r.lastPlayable !== undefined && r.lastPlayable !== lastPlayable) {
      return reject(REASONS.RECEIPT_INCONSISTENT, { field: 'lastPlayable' });
    }
    if (r.quietFrom !== undefined && r.quietFrom !== quietFrom) {
      return reject(REASONS.RECEIPT_INCONSISTENT, { field: 'quietFrom' });
    }
    f.receipt = {
      receivedAt: ev.at,
      intervals,
      lastPlayable,
      quietFrom,
      late: gen.endedAt !== null,
    };
    return accept({ gen: gen.id, late: gen.endedAt !== null });
  }

  _ack(ev) {
    const gen = this._genById.get(ev.gen);
    if (!gen) return reject(REASONS.UNKNOWN_GENERATION, { gen: ev.gen });
    const pj = gen.postJoin.get(ev.gatewayId);
    if (!pj) return reject(REASONS.NOT_POST_JOIN_MEMBER, { gatewayId: ev.gatewayId });
    if (pj.acked) return reject(REASONS.DUPLICATE_ACK);
    pj.acked = true;
    pj.ackedAt = ev.at;
    return accept({ gen: gen.id, late: gen.endedAt !== null });
  }

  isMemberAt(gatewayId, frame) {
    const m = this._member(gatewayId);
    if (!m || !m.active) return false;
    return iv.isNonNegInt(frame) ? m.joinedAt <= frame : m.active;
  }

  _memberState(f) {
    if (f.receipt) return MEMBER_STATE.CONFIRMED;
    if (f.lostAtFreeze || f.lostAfter) return MEMBER_STATE.UNKNOWN_LOST;
    if (f.leftAfter) return MEMBER_STATE.UNKNOWN_LEFT;
    return MEMBER_STATE.PENDING;
  }

  summarizeGen(id) {
    const gen = this._genById.get(id);
    if (!gen) return null;
    const members = [];
    const unknown = [];
    let reported = [];
    for (const [gatewayId, f] of gen.frozen) {
      const state = this._memberState(f);
      const entry = {
        gatewayId,
        state,
        lostAtFreeze: f.lostAtFreeze,
        leftAfter: f.leftAfter,
        lostAfter: f.lostAfter,
        receipt: f.receipt ? { ...f.receipt } : null,
      };
      members.push(entry);
      if (f.receipt) {
        reported = iv.union(reported, f.receipt.intervals);
      } else {
        unknown.push(gatewayId);
      }
    }

    const postJoin = [...gen.postJoin.values()].map((p) => ({
      gatewayId: p.gatewayId,
      joinedAt: p.joinedAt,
      state: MEMBER_STATE.MUTED_ON_JOIN,
      acked: p.acked,
      ackedAt: p.ackedAt,
      left: p.left,
      lost: p.lost,
    }));

    // All ranges are analyzed from the mute frame onward.
    const possiblyAudible = iv.clip(reported, gen.startedAt, null);
    let confirmedQuiet = [];
    let quietFrom = null;
    let lastPlayable = iv.maxEnd(possiblyAudible);

    if (unknown.length === 0) {
      if (possiblyAudible.length === 0) {
        quietFrom = gen.startedAt;
      } else if (lastPlayable !== null) {
        quietFrom = lastPlayable;
      }
      if (quietFrom !== null) {
        confirmedQuiet = [{ lo: quietFrom, hi: null }];
      }
    } else {
      // An unproven member may still be playing any post-mute frame:
      // the possibly-audible tail is open and nothing post-mute is proven quiet.
      lastPlayable = null;
    }

    const allConfirmed = unknown.length === 0;
    const status = gen.endedAt === null
      ? GEN_STATUS.ACTIVE
      : GEN_STATUS.RESUMED;

    return {
      id: gen.id,
      status,
      startedAt: gen.startedAt,
      endedAt: gen.endedAt,
      frozenRoster: [...gen.frozen.keys()],
      members,
      postJoin,
      unknownMembers: unknown,
      allConfirmed,
      possiblyAudible,
      confirmedQuiet,
      quietFrom,
      lastPlayable,
    };
  }

  getActiveSummary() {
    return this._activeGenId === null ? null : this.summarizeGen(this._activeGenId);
  }

  getHistory() {
    return this._gens.map((g) => this.summarizeGen(g.id));
  }

  snapshot() {
    return {
      at: this._lastFrame,
      activeGenId: this._activeGenId,
      membership: [...this._membership.entries()].map(([gatewayId, m]) => ({
        gatewayId,
        active: m.active,
        lost: m.lost,
        joinedAt: m.joinedAt,
        leftAt: m.leftAt,
      })),
      generations: this.getHistory(),
    };
  }
}

export {
  REASONS,
  MEMBER_STATE,
  GEN_STATUS,
  computeGatewayReceipt,
  MuteAggregator,
};
