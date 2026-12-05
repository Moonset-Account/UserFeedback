// adjudicator.mjs
//
// Batch adjudication library for service-identity issuance.
//
// Window semantics (discrete integer windows starting at 1):
//   1. Expiry: a letter with expiresAt=E is usable through window E and is
//      removed at the start of window E+1.
//   2. Withdrawals submitted for the window are processed next.  An
//      application withdrawal revokes its identity (if issued) and returns,
//      letter by letter, every remaining share still held from the original
//      guarantee letters.  Returned shares are available for adjudication in
//      the same window.  Letters that already expired simply keep their
//      returned shares off the books.
//   3. Adjudication: pending applications are batched.  Every applicant can
//      hold at most one active identity at a time (identities last until
//      withdrawal), so per applicant only its smallest-id pending
//      application enters a window; the batch then issues an identity for
//      every candidate whose own beneficiary letter pool can satisfy its
//      share and distinct-domain requirements — i.e. the greatest feasible
//      number of identities across applicants.  An infeasible candidate is
//      rejected for this window but stays pending for later windows.  Each
//      issued identity records the exact letters (and integer shares) it
//      occupies.
//
// Eligibility of a guarantee letter at window W:
//   - within its validity window (startsAt <= W <= expiresAt) and still has
//     available shares;
//   - the guarantor was certified before W (certifiedAt < W).  An institution
//     certified at window W may only guarantee others from W+1 onward, so
//     newcomers in the same window cannot vouch one another onto the roster.
//   - self-guarantees (guarantor === applicant) are never eligible.
//
// Certification is sticky: once an institution is certified it stays
// certified even after all of its own service identities are withdrawn;
// withdrawal terminates identities, not the institution's certified status.

import { allocate, canAllocateGroup } from './solver.mjs';

export class AdjudicationError extends Error {
  constructor(message) {
    super(message);
    this.name = 'AdjudicationError';
  }
}

function isPositiveInteger(value) {
  return Number.isInteger(value) && value > 0;
}

function compareIds(a, b) {
  const na = Number(a);
  const nb = Number(b);
  if (
    Number.isFinite(na) &&
    Number.isFinite(nb) &&
    String(na) === String(a) &&
    String(nb) === String(b)
  ) {
    return na - nb;
  }
  return String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0;
}

export class BatchAdjudicator {
  /**
   * @param {object} input
   * @param {Array}  input.institutions [{ id, domain, level?, certifiedAt? }]
   *                    certifiedAt defaults to 0 (certified before window 1).
   * @param {Array}  input.applications  [{ id, applicant, shares, domains }]
   * @param {Array}  input.letters       [{ id, guarantor, beneficiary, shares, startsAt?, expiresAt }]
   * @param {Array}  [input.events]      [{ type:'withdraw', window, applicationId }]
   */
  constructor(input = {}) {
    const {
      institutions = [],
      applications = [],
      letters = [],
      events = [],
    } = input;

    this.institutions = new Map();
    this.applications = new Map();
    this.letters = new Map();
    this.events = [];

    this._validateAndLoadInstitutions(institutions);
    this._validateAndLoadApplications(applications);
    this._validateAndLoadLetters(letters);
    this._validateAndLoadEvents(events);

    // Mutable runtime state.
    this.available = new Map(); // letterId -> free integer shares
    for (const letter of this.letters.values()) {
      this.available.set(letter.id, letter.shares);
    }
    this.issued = new Map(); // applicationId -> identity record
    this.identitySeq = 0;
    this.processedWindows = 0;
    this.results = [];
    this.ledger = []; // every share movement, chronological
  }

  // ---------------------------------------------------------------- loading

  _validateAndLoadInstitutions(institutions) {
    if (!Array.isArray(institutions)) {
      throw new AdjudicationError('institutions must be an array');
    }
    for (const inst of institutions) {
      if (!inst || typeof inst !== 'object') {
        throw new AdjudicationError('institution entries must be objects');
      }
      const { id, domain, level = null, certifiedAt = 0 } = inst;
      if (typeof id !== 'string' || id.length === 0) {
        throw new AdjudicationError('institution.id must be a non-empty string');
      }
      if (this.institutions.has(id)) {
        throw new AdjudicationError(`duplicate institution id: ${id}`);
      }
      if (typeof domain !== 'string' || domain.length === 0) {
        throw new AdjudicationError(`institution ${id}: domain must be a non-empty string`);
      }
      if (!Number.isInteger(certifiedAt) || certifiedAt < 0) {
        throw new AdjudicationError(`institution ${id}: certifiedAt must be a non-negative integer`);
      }
      if (level !== null && !Number.isInteger(level)) {
        throw new AdjudicationError(`institution ${id}: level must be an integer or null`);
      }
      this.institutions.set(id, { id, domain, level, certifiedAt });
    }
  }

  _validateAndLoadApplications(applications) {
    if (!Array.isArray(applications)) {
      throw new AdjudicationError('applications must be an array');
    }
    for (const app of applications) {
      if (!app || typeof app !== 'object') {
        throw new AdjudicationError('application entries must be objects');
      }
      const { id, applicant, shares, domains } = app;
      if (typeof id !== 'string' || id.length === 0) {
        throw new AdjudicationError('application.id must be a non-empty string');
      }
      if (this.applications.has(id)) {
        throw new AdjudicationError(`duplicate application id: ${id}`);
      }
      if (typeof applicant !== 'string' || !this.institutions.has(applicant)) {
        throw new AdjudicationError(`application ${id}: unknown applicant institution: ${applicant}`);
      }
      if (!isPositiveInteger(shares)) {
        throw new AdjudicationError(`application ${id}: shares must be a positive integer`);
      }
      if (!isPositiveInteger(domains)) {
        throw new AdjudicationError(`application ${id}: domains must be a positive integer`);
      }
      this.applications.set(id, {
        id,
        applicant,
        shares,
        domains,
        status: 'pending',
      });
    }
  }

  _validateAndLoadLetters(letters) {
    if (!Array.isArray(letters)) {
      throw new AdjudicationError('letters must be an array');
    }
    for (const letter of letters) {
      if (!letter || typeof letter !== 'object') {
        throw new AdjudicationError('letter entries must be objects');
      }
      const {
        id,
        guarantor,
        beneficiary,
        shares,
        startsAt = 1,
        expiresAt,
      } = letter;
      if (typeof id !== 'string' || id.length === 0) {
        throw new AdjudicationError('letter.id must be a non-empty string');
      }
      if (this.letters.has(id)) {
        throw new AdjudicationError(`duplicate letter id: ${id}`);
      }
      if (typeof guarantor !== 'string' || !this.institutions.has(guarantor)) {
        throw new AdjudicationError(`letter ${id}: unknown guarantor institution: ${guarantor}`);
      }
      if (typeof beneficiary !== 'string' || !this.institutions.has(beneficiary)) {
        throw new AdjudicationError(`letter ${id}: unknown beneficiary institution: ${beneficiary}`);
      }
      if (!isPositiveInteger(shares)) {
        throw new AdjudicationError(`letter ${id}: shares must be a positive integer`);
      }
      if (!Number.isInteger(expiresAt) || expiresAt < 1) {
        throw new AdjudicationError(`letter ${id}: expiresAt must be a positive integer`);
      }
      if (!Number.isInteger(startsAt) || startsAt < 1) {
        throw new AdjudicationError(`letter ${id}: startsAt must be a positive integer`);
      }
      if (startsAt > expiresAt) {
        throw new AdjudicationError(`letter ${id}: startsAt cannot be later than expiresAt`);
      }
      const guarantorInst = this.institutions.get(guarantor);
      this.letters.set(id, {
        id,
        guarantor,
        guarantorDomain: guarantorInst.domain,
        beneficiary,
        shares,
        startsAt,
        expiresAt,
      });
    }
  }

  _validateAndLoadEvents(events) {
    if (!Array.isArray(events)) {
      throw new AdjudicationError('events must be an array');
    }
    for (const event of events) {
      if (!event || typeof event !== 'object') {
        throw new AdjudicationError('event entries must be objects');
      }
      if (event.type !== 'withdraw') {
        throw new AdjudicationError(`unsupported event type: ${event.type}`);
      }
      const { window, applicationId } = event;
      if (!isPositiveInteger(window)) {
        throw new AdjudicationError('withdraw event: window must be a positive integer');
      }
      if (typeof applicationId !== 'string' || !this.applications.has(applicationId)) {
        throw new AdjudicationError(`withdraw event: unknown application: ${applicationId}`);
      }
      this.events.push({ type: 'withdraw', window, applicationId });
    }
    this.events.sort((a, b) =>
      a.window !== b.window
        ? a.window - b.window
        : compareIds(a.applicationId, b.applicationId),
    );
  }

  // ---------------------------------------------------------------- helpers

  _eventsAt(window) {
    return this.events.filter((e) => e.window === window);
  }

  _letterEligibility(letter, window) {
    if (window < letter.startsAt) {
      return { eligible: false, reason: 'not_started' };
    }
    if (window > letter.expiresAt) {
      return { eligible: false, reason: 'expired' };
    }
    // Self-guarantees are invalid in every window, regardless of timing.
    if (letter.guarantor === letter.beneficiary) {
      return { eligible: false, reason: 'self_guarantee' };
    }
    const guarantor = this.institutions.get(letter.guarantor);
    if (guarantor.certifiedAt >= window) {
      return { eligible: false, reason: 'guarantor_not_certified_before_window' };
    }
    if ((this.available.get(letter.id) ?? 0) <= 0) {
      return { eligible: false, reason: 'exhausted' };
    }
    return { eligible: true, reason: null };
  }

  _eligibleLettersFor(applicant, window) {
    const pool = [];
    for (const letter of this.letters.values()) {
      if (letter.beneficiary !== applicant) continue;
      const check = this._letterEligibility(letter, window);
      if (check.eligible) {
        pool.push({
          id: letter.id,
          guarantor: letter.guarantor,
          domain: letter.guarantorDomain,
          expiresAt: letter.expiresAt,
        });
      }
    }
    return pool;
  }

  // -------------------------------------------------------------- lifecycle

  /**
   * Process one window: expiry -> withdrawals -> batch adjudication.
   * @returns {object} the per-window result snapshot (also stored).
   */
  processWindow(window) {
    if (!isPositiveInteger(window)) {
      throw new AdjudicationError('window must be a positive integer');
    }
    if (window !== this.processedWindows + 1) {
      throw new AdjudicationError(
        `windows must be processed in order; expected ${this.processedWindows + 1}, got ${window}`,
      );
    }

    // 1. Expiry: letters whose validity ended before this window leave the books.
    const expiredLetterIds = [];
    for (const letter of this.letters.values()) {
      if (letter.expiresAt < window && this.available.has(letter.id)) {
        expiredLetterIds.push(letter.id);
        this.available.delete(letter.id);
      }
    }

    // 2. Withdrawals for this window.
    const withdrawals = [];
    for (const event of this._eventsAt(window)) {
      withdrawals.push(this._processWithdrawal(event, window));
    }

    // 3. Batch adjudication over pending applications.  An applicant holds at
    //    most one active identity at a time (identities last until
    //    withdrawal), so at most one pending application per applicant enters
    //    a batch: the one with the smallest application id.  Other pending
    //    applications remain queued for later windows.
    const candidates = [];
    const seenApplicants = new Set();
    const pending = [...this.applications.values()]
      .filter((app) => app.status === 'pending')
      .sort((a, b) => compareIds(a.id, b.id));
    for (const app of pending) {
      if (seenApplicants.has(app.applicant)) continue;
      if (this.issued.has(app.id)) continue;
      const active = [...this.issued.values()].some(
        (identity) => identity.applicant === app.applicant,
      );
      if (active) continue;
      seenApplicants.add(app.applicant);
      candidates.push(app);
    }
    candidates.sort((a, b) => compareIds(a.id, b.id));

    const chosen = this._chooseSubset(candidates, window);
    const chosenIds = new Set(chosen.map((app) => app.id));
    const issuances = [];
    for (const app of chosen) {
      issuances.push(this._issue(app, window));
    }
    const rejected = candidates
      .filter((app) => !chosenIds.has(app.id))
      .map((app) => app.id);

    const snapshot = {
      window,
      expiredLetterIds,
      withdrawals,
      letters: this._letterSnapshot(window),
      pendingApplicationIds: [...this.applications.values()]
        .filter((app) => app.status === 'pending')
        .map((app) => app.id)
        .sort(compareIds),
      candidateApplicationIds: candidates.map((app) => app.id),
      issued: issuances,
      rejectedApplicationIds: rejected,
      identities: this._identitySnapshot(),
      institutions: this._institutionSnapshot(),
    };
    this.processedWindows = window;
    this.results.push(snapshot);
    return snapshot;
  }

  _processWithdrawal(event, window) {
    const applicationId = event.applicationId;
    const app = this.applications.get(applicationId);
    const identity = this.issued.get(applicationId);
    const returned = [];

    if (identity) {
      // Return, letter by letter, every remaining share of the original
      // guarantee letters this identity occupied.
      for (const usage of identity.allocations) {
        const letter = this.letters.get(usage.letterId);
        const record = {
          letterId: usage.letterId,
          guarantor: usage.guarantor,
          domain: usage.domain,
          shares: usage.shares,
          restored: false,
        };
        if (window <= letter.expiresAt && this.available.has(letter.id)) {
          this.available.set(
            letter.id,
            (this.available.get(letter.id) ?? 0) + usage.shares,
          );
          record.restored = true;
        }
        returned.push(record);
        this.ledger.push({
          window,
          kind: 'return',
          applicationId,
          identityId: identity.identityId,
          letterId: usage.letterId,
          guarantor: usage.guarantor,
          domain: usage.domain,
          shares: usage.shares,
          restored: record.restored,
        });
      }
      this.issued.delete(applicationId);
      app.status = 'withdrawn';
      return {
        applicationId,
        identityId: identity.identityId,
        hadIdentity: true,
        returned,
      };
    }

    // Withdrawal of an application that never received an identity.
    if (app.status === 'pending') app.status = 'withdrawn';
    return { applicationId, identityId: null, hadIdentity: false, returned };
  }

  _chooseSubset(candidates, window) {
    // Letters are beneficiary-specific, so evaluate each candidate against
    // its own applicant's letter pool.  Candidate selection upstream already
    // enforces at most one pending application per applicant per window.
    const chosen = [];
    for (const app of candidates) {
      const letters = this._eligibleLettersFor(app.applicant, window);
      const feasible = canAllocateGroup(
        letters,
        this.available,
        [{ shares: app.shares, domains: app.domains }],
      );
      if (feasible) chosen.push(app);
    }
    chosen.sort((a, b) => compareIds(a.id, b.id));
    return chosen;
  }

  _issue(app, window) {
    const letters = this._eligibleLettersFor(app.applicant, window);
    const allocations = allocate(letters, this.available, {
      shares: app.shares,
      domains: app.domains,
    });
    if (allocations === null) {
      throw new AdjudicationError(
        `internal error: allocation failed for chosen application ${app.id}`,
      );
    }
    for (const piece of allocations) {
      this.ledger.push({
        window,
        kind: 'hold',
        applicationId: app.id,
        letterId: piece.letterId,
        guarantor: piece.guarantor,
        domain: piece.domain,
        shares: piece.shares,
      });
    }
    this.identitySeq += 1;
    const identityId = `ID-${String(this.identitySeq).padStart(4, '0')}`;
    const identity = {
      identityId,
      applicationId: app.id,
      applicant: app.applicant,
      issuedAt: window,
      allocations,
    };
    this.issued.set(app.id, identity);
    app.status = 'issued';
    return identity;
  }

  // -------------------------------------------------------------- snapshots

  _letterSnapshot(window) {
    const rows = [];
    for (const letter of this.letters.values()) {
      if (window > letter.expiresAt) continue; // expired letters are off the books
      const check = this._letterEligibility(letter, window);
      rows.push({
        id: letter.id,
        guarantor: letter.guarantor,
        beneficiary: letter.beneficiary,
        domain: letter.guarantorDomain,
        availableShares: this.available.get(letter.id) ?? 0,
        totalShares: letter.shares,
        expiresAt: letter.expiresAt,
        eligible: check.eligible,
        reason: check.reason,
      });
    }
    rows.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    return rows;
  }

  _identitySnapshot() {
    return [...this.issued.values()]
      .map((identity) => ({
        identityId: identity.identityId,
        applicationId: identity.applicationId,
        applicant: identity.applicant,
        issuedAt: identity.issuedAt,
        allocations: identity.allocations.map((piece) => ({ ...piece })),
      }))
      .sort((a, b) => compareIds(a.applicationId, b.applicationId));
  }

  _institutionSnapshot() {
    return [...this.institutions.values()]
      .map((inst) => ({ ...inst }))
      .sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  }

  /**
   * Process every window through the horizon implied by letter expiries and
   * submitted withdrawal events (at least one window).
   */
  run() {
    const horizons = [1];
    for (const letter of this.letters.values()) horizons.push(letter.expiresAt);
    for (const event of this.events) horizons.push(event.window);
    const horizon = Math.max(...horizons);
    while (this.processedWindows < horizon) {
      this.processWindow(this.processedWindows + 1);
    }
    return this.getResult();
  }

  getResult() {
    return {
      processedWindows: this.processedWindows,
      windows: this.results.map((snapshot) => ({ ...snapshot })),
      identities: this._identitySnapshot(),
      institutions: this._institutionSnapshot(),
      ledger: this.ledger.map((entry) => ({ ...entry })),
    };
  }
}

/**
 * Convenience functional API: build an adjudicator and run to completion.
 */
export function adjudicate(input) {
  return new BatchAdjudicator(input).run();
}
