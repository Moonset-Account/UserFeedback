// Identity migration store: old directory, new signing subjects, verified
// bilateral attestation records, and per-batch graph construction.

import { edgeKey } from './matching.mjs';

const NON_NEGATIVE_INTEGER = /^(0|[1-9][0-9]*)$/;

function assertNonEmptyString(value, label) {
  if (typeof value !== 'string' || value.length === 0) {
    throw new TypeError(`${label} must be a non-empty string`);
  }
}

// Create the immutable input store.
//
// accounts: [{ id, deprecated? }]
// subjects: [{ id }]
// records:  [{ id, accountId, subjectId, batch, expiresAt }]
//   - expiresAt is a non-negative integer timestamp (epoch milliseconds);
//     a record is active at time t exactly when t < expiresAt.
//   - multiple records may back the same (account, subject) edge inside one
//     batch; the edge stays active while at least one of them is active.
export function createStore({ accounts = [], subjects = [], records = [] } = {}) {
  if (!Array.isArray(accounts) || !Array.isArray(subjects) || !Array.isArray(records)) {
    throw new TypeError('accounts, subjects and records must be arrays');
  }

  const accountById = new Map();
  for (const account of accounts) {
    if (account === null || typeof account !== 'object') {
      throw new TypeError('each account must be an object');
    }
    assertNonEmptyString(account.id, 'account.id');
    if (accountById.has(account.id)) {
      throw new Error(`duplicate account id: ${account.id}`);
    }
    accountById.set(account.id, {
      id: account.id,
      deprecated: account.deprecated === true,
    });
  }

  const subjectIds = [];
  const subjectById = new Map();
  for (const subject of subjects) {
    if (subject === null || typeof subject !== 'object') {
      throw new TypeError('each subject must be an object');
    }
    assertNonEmptyString(subject.id, 'subject.id');
    if (subjectById.has(subject.id)) {
      throw new Error(`duplicate subject id: ${subject.id}`);
    }
    const entry = { id: subject.id };
    subjectById.set(subject.id, entry);
    subjectIds.push(subject.id);
  }

  const recordById = new Map();
  for (const record of records) {
    if (record === null || typeof record !== 'object') {
      throw new TypeError('each record must be an object');
    }
    assertNonEmptyString(record.id, 'record.id');
    if (recordById.has(record.id)) {
      throw new Error(`duplicate record id: ${record.id}`);
    }
    assertNonEmptyString(record.accountId, `record ${record.id}.accountId`);
    assertNonEmptyString(record.subjectId, `record ${record.id}.subjectId`);
    assertNonEmptyString(record.batch, `record ${record.id}.batch`);
    if (typeof record.expiresAt !== 'number'
        || !Number.isSafeInteger(record.expiresAt)
        || record.expiresAt < 0) {
      throw new TypeError(`record ${record.id}.expiresAt must be a non-negative safe integer`);
    }
    if (!accountById.has(record.accountId)) {
      throw new Error(`record ${record.id} references unknown account: ${record.accountId}`);
    }
    if (!subjectById.has(record.subjectId)) {
      throw new Error(`record ${record.id} references unknown subject: ${record.subjectId}`);
    }
    recordById.set(record.id, { ...record });
  }

  return {
    accounts: accountById,
    subjectIds,
    subjects: subjectById,
    records: recordById,
  };
}

export function isRecordActive(record, now) {
  if (typeof now !== 'number' || !Number.isSafeInteger(now) || now < 0) {
    throw new TypeError('now must be a non-negative safe integer timestamp');
  }
  return now < record.expiresAt;
}

// All batch ids that appear in records, in first-appearance order.
export function listBatches(store) {
  const seen = new Set();
  const batches = [];
  for (const record of store.records.values()) {
    if (!seen.has(record.batch)) {
      seen.add(record.batch);
      batches.push(record.batch);
    }
  }
  return batches;
}

// All accounts (deprecated included) that ever participate in a batch.
export function batchMembers(store, batch) {
  const involved = new Set();
  for (const record of store.records.values()) {
    if (record.batch === batch) involved.add(record.accountId);
  }
  return involved;
}

// Build the bipartite graph view of one batch at time `now`.
// Deprecated accounts are intentionally excluded from the left side; their
// attestations are ignored rather than treated as binding obligations.
//
// The left side is the set of non-deprecated accounts attached to the batch
// by ANY record (active or not). An account whose last active edge expired
// therefore stays in the view with an empty candidate list, so the decision
// surfaces an unbound account instead of silently dropping it. `members` can
// be supplied to pin the batch membership even when a record is removed.
export function buildBatchView(store, batch, now, members = batchMembers(store, batch)) {
  const left = [...members]
    .filter((id) => store.accounts.get(id) !== undefined
      && !store.accounts.get(id).deprecated)
    .sort();

  const adj = new Map();
  const recordIds = new Map();

  for (const accountId of left) {
    const neighbors = [];
    const seen = new Set();
    adj.set(accountId, neighbors);
    for (const record of store.records.values()) {
      if (record.batch !== batch
          || record.accountId !== accountId
          || !isRecordActive(record, now)) {
        continue;
      }
      const key = edgeKey(accountId, record.subjectId);
      if (!recordIds.has(key)) recordIds.set(key, []);
      recordIds.get(key).push(record.id);
      if (!seen.has(record.subjectId)) {
        seen.add(record.subjectId);
        neighbors.push(record.subjectId);
      }
    }
  }

  return {
    batch,
    left,
    right: [...store.subjectIds],
    adj,
    recordIds,
  };
}

// A view with one record removed, used to reinterpret a batch after an
// attestation expiry. Other records stay untouched. The batch membership is
// pinned from the original store so the account that owned the removed
// record remains visible (possibly with an empty candidate list).
export function buildBatchViewWithoutRecord(store, batch, recordId, now) {
  const members = batchMembers(store, batch);
  const reduced = {
    ...store,
    records: new Map(
      [...store.records].filter(([id]) => id !== recordId),
    ),
  };
  return buildBatchView(reduced, batch, now, members);
}
