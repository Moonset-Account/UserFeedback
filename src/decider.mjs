// Binding decisions per migration batch.
//
// Statuses:
//   empty       - no non-deprecated account participates in the batch
//   infeasible  - no complete assignment exists (some account cannot be bound)
//   unique      - exactly one covering assignment; every binding is forced
//   ambiguous   - multiple covering assignments exist
//
// Forced bindings (present in every covering assignment) are the only ones
// auto-enabled. Ambiguous batches additionally carry two legal assignments.

import {
  alternativeMatching,
  edgeKey,
  matchingDecomposition,
  maximumMatching,
} from './matching.mjs';
import {
  buildBatchView,
  buildBatchViewWithoutRecord,
  isRecordActive,
  listBatches,
} from './store.mjs';

function assignmentFromMatching(matching) {
  return [...matching.entries()]
    .map(([accountId, subjectId]) => ({ accountId, subjectId }))
    .sort((a, b) => (a.accountId < b.accountId ? -1 : a.accountId > b.accountId ? 1 : 0));
}

export function decideView(view) {
  if (view.left.length === 0) {
    return {
      batch: view.batch,
      status: 'empty',
      leftAccounts: [],
      autoEnabled: [],
      unboundAccounts: [],
      alternatives: null,
      edges: [],
    };
  }

  const matching = maximumMatching(view);

  if (matching.size !== view.left.length) {
    const covered = new Set(matching.keys());
    return {
      batch: view.batch,
      status: 'infeasible',
      leftAccounts: [...view.left],
      autoEnabled: [],
      unboundAccounts: view.left.filter((id) => !covered.has(id)),
      alternatives: null,
      edges: view.left.map((accountId) => ({
        accountId,
        candidates: [...(view.adj.get(accountId) ?? [])],
      })),
    };
  }

  const decomposition = matchingDecomposition(view, matching);

  const autoEnabled = [];
  for (const [accountId, subjectId] of matching) {
    if (decomposition.isForced(accountId, subjectId)) {
      autoEnabled.push({
        accountId,
        subjectId,
        recordIds: [...(view.recordIds.get(edgeKey(accountId, subjectId)) ?? [])],
      });
    }
  }
  autoEnabled.sort((a, b) => (a.accountId < b.accountId ? -1 : a.accountId > b.accountId ? 1 : 0));

  const edges = view.left.map((accountId) => ({
    accountId,
    candidates: [...(view.adj.get(accountId) ?? [])],
  }));

  const isAmbiguous = view.left.some((accountId) => {
    const subjectId = matching.get(accountId);
    return !decomposition.isForced(accountId, subjectId);
  });

  if (!isAmbiguous) {
    return {
      batch: view.batch,
      status: 'unique',
      leftAccounts: [...view.left],
      autoEnabled,
      unboundAccounts: [],
      alternatives: null,
      edges,
    };
  }

  const second = alternativeMatching(view, matching, decomposition);
  return {
    batch: view.batch,
    status: 'ambiguous',
    leftAccounts: [...view.left],
    autoEnabled,
    unboundAccounts: [],
    alternatives: {
      schemeA: assignmentFromMatching(matching),
      schemeB: assignmentFromMatching(second),
    },
    edges,
  };
}

// Decide one batch at time `now`.
export function decideBatch(store, batch, now) {
  return decideView(buildBatchView(store, batch, now));
}

// Decide every batch referenced by the records, ordered by first appearance.
export function evaluateAll(store, now) {
  return listBatches(store).map((batch) => decideBatch(store, batch, now));
}

function keyOf(binding) {
  return edgeKey(binding.accountId, binding.subjectId);
}

// Reinterpret only the batch of one attestation record after that record
// expires. Other batches are provably unaffected and are not recomputed;
// their current decisions are returned for completeness.
//
// Returns:
//   recordId, batch, alreadyInactive, edgeRemoved,
//   before, after, guaranteesLost, otherBatches
//
// guaranteesLost lists forced bindings present before expiry but absent after
// it. Under an edge removal the forced set cannot shrink while a complete
// assignment still exists, so a non-empty list means the batch became
// infeasible; each entry carries the backing records that remained.
export function evaluateExpiry(store, recordId, now) {
  const record = store.records.get(recordId);
  if (record === undefined) {
    throw new Error(`unknown record: ${recordId}`);
  }

  const before = decideBatch(store, record.batch, now);
  const alreadyInactive = !isRecordActive(record, now);

  let after = before;
  let edgeRemoved = false;
  if (!alreadyInactive) {
    const beforeView = buildBatchView(store, record.batch, now);
    const afterView = buildBatchViewWithoutRecord(store, record.batch, recordId, now);
    after = decideView(afterView);
    const beforeNeighbors = new Set(beforeView.adj.get(record.accountId) ?? []);
    const afterNeighbors = new Set(afterView.adj.get(record.accountId) ?? []);
    for (const subject of beforeNeighbors) {
      if (!afterNeighbors.has(subject)) {
        edgeRemoved = true;
        break;
      }
    }
  }

  const beforeKeys = new Map(before.autoEnabled.map((b) => [keyOf(b), b]));
  const afterKeys = new Map(after.autoEnabled.map((b) => [keyOf(b), b]));

  const guaranteesLost = [...beforeKeys.values()]
    .filter((b) => !afterKeys.has(keyOf(b)))
    .map((b) => ({
      accountId: b.accountId,
      subjectId: b.subjectId,
      recordIds: [...b.recordIds],
    }));

  const otherBatches = listBatches(store)
    .filter((batch) => batch !== record.batch)
    .map((batch) => decideBatch(store, batch, now));

  return {
    recordId,
    batch: record.batch,
    alreadyInactive,
    edgeRemoved,
    before,
    after,
    guaranteesLost,
    otherBatches,
  };
}
