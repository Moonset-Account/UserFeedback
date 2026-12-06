// Registration service: conflict judgement + atomic commit.
//
// Concurrency model
// -----------------
// All mutating operations are enqueued on a single promise chain and run
// their check-and-commit critical section synchronously (there is no await
// inside the section).  Two concurrent register calls are therefore
// linearised in call order: the first committed template is visible to the
// second's conflict check.  A batch is planned and fully checked before any
// record is inserted, so a rejected batch never leaves partial templates.
//
// Privacy
// -------
// Receipts and audit events use an explicit allowlist.  Raw interval arrays
// and rate bounds are never attached to them; receipts carry only ids,
// versions, counts, a one-way digest and a timestamp.

import { normalizeTemplate, rhythmDigest, TemplateValidationError } from './template.js';
import { judgeConflict } from './conflict.js';

export class RegistrationError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'RegistrationError';
    this.code = code;
    Object.assign(this, details);
  }
}

function defaultClock() {
  return new Date().toISOString();
}

/** JSON-lines logger sink writing redacted audit events to a writable stream. */
export function createJsonLineLogger(stream = process.stdout) {
  return (event) => {
    stream.write(`${JSON.stringify(event)}\n`);
  };
}

export class RhythmRegistry {
  /**
   * @param {object} [options]
   * @param {(event: object) => void} [options.logger] sink for redacted audit events
   * @param {() => string} [options.clock] injectable ISO timestamp clock
   */
  constructor({ logger = null, clock = defaultClock } = {}) {
    /** @type {Map<string, Record<string, any>>} */
    this._records = new Map();
    this._idSeq = 0;
    /** @type {object[]} */
    this._audit = [];
    this._auditSeq = 0;
    this._sink = typeof logger === 'function' ? logger : null;
    this._clock = clock;
    this._chain = Promise.resolve();
  }

  // ------------------------------------------------------------------ reads

  /** Number of committed templates. */
  get size() {
    return this._records.size;
  }

  has(id) {
    return this._records.has(String(id));
  }

  /** Ordered list of committed template ids (insertion order). */
  listIds() {
    return [...this._records.keys()];
  }

  /** Redacted safe metadata for every committed template. */
  snapshot() {
    return [...this._records.values()].map((r) => this._safeRecord(r));
  }

  /** Redacted safe metadata for one template. */
  describe(id) {
    const r = this._records.get(String(id));
    return r ? this._safeRecord(r) : null;
  }

  /**
   * Corpus adapter consumed by judgeConflict.
   * @returns {{id:string, tpl:import('./template.js').NormalizedTemplate}[]}
   */
  _conflictCorpus() {
    return [...this._records.values()].map((r) => ({ id: r.id, tpl: r.tpl }));
  }

  /**
   * The registration judgement interface.  Returns exactly
   * `{ conflict, templateIds }` for the current committed state.
   *
   * @param {object} spec raw template spec
   * @returns {{conflict:boolean, templateIds:string[]}}
   */
  judge(spec) {
    return judgeConflict(spec, this);
  }

  /** Redacted audit trail (a copy; events never contain raw rhythm data). */
  getAuditLog() {
    return this._audit.map((e) => ({ ...e }));
  }

  // -------------------------------------------------------------- internals

  _safeRecord(r) {
    return {
      templateId: r.id,
      owner: r.owner,
      version: r.version,
      status: 'committed',
      intervalCount: r.tpl.length,
      allowRepeat: r.tpl.allowRepeat,
      digest: r.digest,
      createdAt: r.createdAt,
      updatedAt: r.updatedAt,
    };
  }

  /** Append + emit a redacted audit event. */
  _auditEvent(event) {
    this._auditSeq += 1;
    const entry = Object.freeze({ seq: this._auditSeq, at: this._clock(), ...event });
    this._audit.push(entry);
    if (this._sink) {
      try {
        this._sink(entry);
      } catch {
        // A failing log sink must never change registration semantics.
      }
    }
    return entry;
  }

  /**
   * Serialise a synchronous critical section behind the promise chain.
   * The queued function must not await; check-and-commit is atomic w.r.t.
   * other queued sections.
   */
  _enqueue(task) {
    const run = this._chain.then(() => task());
    // Keep the chain alive even if a task rejects; the returned promise keeps
    // the original outcome for the caller.
    this._chain = run.then(
      () => undefined,
      () => undefined,
    );
    return run;
  }

  /** Generate a unused service-assigned id, bumping the numeric sequence. */
  _generateId(taken) {
    let seq = this._idSeq + 1;
    for (;;) {
      const candidate = `TPL-${String(seq).padStart(6, '0')}`;
      if (!this._records.has(candidate) && !taken.has(candidate)) {
        taken.add(candidate);
        return { id: candidate, seq };
      }
      seq += 1;
    }
  }

  _receipt(r) {
    return {
      templateId: r.id,
      version: r.version,
      status: 'committed',
      intervalCount: r.tpl.length,
      allowRepeat: r.tpl.allowRepeat,
      digest: r.digest,
      committedAt: r.updatedAt ?? r.createdAt,
    };
  }

  // ------------------------------------------------------------- operations

  /**
   * Register one new template.
   *
   * @param {object} spec template spec (see normalizeTemplate)
   * @returns {Promise<{ok:true, receipt:object} | {ok:false, code:string, judgment?:object}>}
   */
  register(spec) {
    return this._enqueue(() => this._commitRegister(spec));
  }

  _commitRegister(spec) {
    const tpl = normalizeTemplate(spec); // throws TemplateValidationError
    const id = tpl.id ?? this._generateId(new Set()).id;
    if (tpl.id && this._records.has(id)) {
      this._auditEvent({
        op: 'register',
        outcome: 'rejected-duplicate-id',
        templateId: id,
      });
      return { ok: false, code: 'DUPLICATE_ID', templateId: id };
    }

    const judgment = judgeConflict(tpl, this);
    if (judgment.conflict) {
      this._auditEvent({
        op: 'register',
        outcome: 'rejected-conflict',
        templateId: id,
        conflictIds: [...judgment.templateIds],
      });
      return { ok: false, code: 'CONFLICT', judgment };
    }

    const now = this._clock();
    const record = {
      id,
      owner: tpl.owner,
      version: 1,
      tpl,
      digest: rhythmDigest(tpl),
      createdAt: now,
      updatedAt: now,
    };
    this._records.set(id, record);
    if (!tpl.id) {
      const numeric = Number(id.slice(4));
      if (Number.isSafeInteger(numeric)) this._idSeq = Math.max(this._idSeq, numeric);
    }
    this._auditEvent({
      op: 'register',
      outcome: 'committed',
      templateId: id,
      version: 1,
      intervalCount: tpl.length,
      allowRepeat: tpl.allowRepeat,
    });
    return { ok: true, receipt: this._receipt(record) };
  }

  /**
   * Atomically register a batch of templates.  Every spec is validated and
   * the whole batch is conflict-checked (against committed templates and
   * against earlier batch members) before anything is inserted.
   *
   * @param {object[]} specs
   * @returns {Promise<{ok:true, receipts:object[]} | {ok:false, code:string, judgment:object, findings:object[]}>}
   */
  registerBatch(specs) {
    return this._enqueue(() => this._commitBatch(specs));
  }

  _commitBatch(specs) {
    if (!Array.isArray(specs) || specs.length === 0) {
      throw new TemplateValidationError('registerBatch requires a non-empty array of templates', {
        field: 'batch',
      });
    }
    if (specs.length > 512) {
      throw new TemplateValidationError('a batch may contain at most 512 templates', { field: 'batch' });
    }

    // Phase 1: validate + plan ids (pure; no state mutation).
    /** @type {{index:number, id:string, tpl:any}[]} */
    const planned = [];
    /** @type {Set<string>} */
    const idSet = new Set();
    for (let i = 0; i < specs.length; i += 1) {
      const tpl = normalizeTemplate(specs[i]);
      let id = tpl.id;
      if (id === null) {
        id = this._generateId(idSet).id;
      } else if (idSet.has(id)) {
        this._auditEvent({
          op: 'batch',
          outcome: 'rejected-duplicate-id',
          batchSize: specs.length,
          templateIds: [id],
        });
        return { ok: false, code: 'DUPLICATE_ID', templateId: id, index: i };
      }
      if (this._records.has(id)) {
        this._auditEvent({
          op: 'batch',
          outcome: 'rejected-duplicate-id',
          batchSize: specs.length,
          templateIds: [id],
        });
        return { ok: false, code: 'DUPLICATE_ID', templateId: id, index: i };
      }
      idSet.add(id);
      planned.push({ index: i, id, tpl });
    }

    // Phase 2: conflict check against committed state + earlier batch members.
    /** @type {{index:number, id:string, judgment:{conflict:boolean, templateIds:string[]}}[]} */
    const findings = [];
    /** @type {string[]} */
    const aggregateIds = [];
    const addAggregate = (id) => {
      if (!aggregateIds.includes(id)) aggregateIds.push(id);
    };
    /** @type {{id:string, tpl:any}[]} */
    const corpus = this._conflictCorpus();
    const conflictingIndices = new Set();

    for (const member of planned) {
      const judgment = judgeConflict(member.tpl, corpus);
      findings.push({ index: member.index, id: member.id, judgment });
      if (judgment.conflict) {
        conflictingIndices.add(member.index);
        addAggregate(member.id);
        for (const otherId of judgment.templateIds) addAggregate(otherId);
      }
      // Later batch members may conflict with this one.
      corpus.push({ id: member.id, tpl: member.tpl });
    }

    if (conflictingIndices.size > 0) {
      const judgment = Object.freeze({
        conflict: true,
        templateIds: Object.freeze(aggregateIds),
      });
      this._auditEvent({
        op: 'batch',
        outcome: 'rejected-conflict',
        batchSize: specs.length,
        rejectedMembers: [...conflictingIndices].sort((a, b) => a - b),
        conflictIds: [...aggregateIds],
      });
      return { ok: false, code: 'CONFLICT', judgment, findings };
    }

    // Phase 3: commit the whole batch (no failure path after validation).
    const now = this._clock();
    /** @type {object[]} */
    const receipts = [];
    const committedIds = [];
    let maxGeneratedSeq = this._idSeq;
    for (const member of planned) {
      const record = {
        id: member.id,
        owner: member.tpl.owner,
        version: 1,
        tpl: member.tpl,
        digest: rhythmDigest(member.tpl),
        createdAt: now,
        updatedAt: now,
      };
      this._records.set(member.id, record);
      receipts.push(this._receipt(record));
      committedIds.push(member.id);
      if (!member.tpl.id) {
        const numeric = Number(member.id.slice(4));
        if (Number.isSafeInteger(numeric)) maxGeneratedSeq = Math.max(maxGeneratedSeq, numeric);
      }
    }
    this._idSeq = maxGeneratedSeq;

    this._auditEvent({
      op: 'batch',
      outcome: 'committed',
      batchSize: specs.length,
      templateIds: committedIds,
      receiptCount: receipts.length,
    });
    return { ok: true, receipts };
  }

  /**
   * Replace an existing template with a new version (its own old version is
   * excluded from conflict checking).  Supports owner verification and
   * optimistic version CAS.
   *
   * @param {string} id existing template id
   * @param {object} spec new template spec
   * @param {{owner?:string, expectedVersion?:number}} [opts]
   */
  replaceTemplate(id, spec, opts = {}) {
    return this._enqueue(() => this._commitReplace(String(id), spec, opts));
  }

  _commitReplace(id, spec, opts) {
    const record = this._records.get(id);
    if (!record) {
      this._auditEvent({ op: 'replace', outcome: 'rejected-not-found', templateId: id });
      return { ok: false, code: 'NOT_FOUND', templateId: id };
    }
    if (opts.owner !== undefined && record.owner !== null && record.owner !== opts.owner) {
      this._auditEvent({
        op: 'replace',
        outcome: 'rejected-forbidden',
        templateId: id,
        fromVersion: record.version,
      });
      return { ok: false, code: 'FORBIDDEN', templateId: id };
    }
    if (opts.expectedVersion !== undefined && record.version !== opts.expectedVersion) {
      this._auditEvent({
        op: 'replace',
        outcome: 'rejected-version',
        templateId: id,
        fromVersion: record.version,
      });
      return {
        ok: false,
        code: 'VERSION_MISMATCH',
        templateId: id,
        currentVersion: record.version,
      };
    }

    const tpl = normalizeTemplate(spec);
    // The template's own previous version must not count as a conflict.
    const corpus = this._conflictCorpus().filter((e) => e.id !== id);
    const judgment = judgeConflict(tpl, corpus);
    if (judgment.conflict) {
      this._auditEvent({
        op: 'replace',
        outcome: 'rejected-conflict',
        templateId: id,
        fromVersion: record.version,
        conflictIds: [...judgment.templateIds],
      });
      return { ok: false, code: 'CONFLICT', templateId: id, judgment };
    }

    const fromVersion = record.version;
    record.tpl = tpl;
    record.version = fromVersion + 1;
    record.digest = rhythmDigest(tpl);
    record.updatedAt = this._clock();
    // Owner is immutable through replacement unless the record had none.
    if (record.owner === null && tpl.owner) record.owner = tpl.owner;

    this._auditEvent({
      op: 'replace',
      outcome: 'committed',
      templateId: id,
      fromVersion,
      toVersion: record.version,
      intervalCount: tpl.length,
      allowRepeat: tpl.allowRepeat,
    });
    return { ok: true, receipt: this._receipt(record) };
  }
}

export { TemplateValidationError };
