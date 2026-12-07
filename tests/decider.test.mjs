import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  createStore,
  decideBatch,
  evaluateAll,
  evaluateExpiry,
  listBatches,
} from '../src/index.mjs';

// Synthetic offline dataset. Batches are independent; each record covers
// exactly one batch and carries an explicit expiry timestamp.
function buildStore() {
  return createStore({
    accounts: [
      { id: 'a1' }, { id: 'a2' }, { id: 'a3' }, { id: 'a4' },
      { id: 'a5' }, { id: 'a6' }, { id: 'a7' }, { id: 'a8' },
      { id: 'a9' }, { id: 'a10' }, { id: 'a11' },
      { id: 'd1', deprecated: true },
    ],
    subjects: [
      { id: 's1' }, { id: 's2' }, { id: 's3' }, { id: 's4' },
      { id: 's5' }, { id: 's6' }, { id: 's7' }, { id: 's8' },
    ],
    records: [
      // B1: unique covering assignment
      { id: 'r1', accountId: 'a1', subjectId: 's1', batch: 'B1', expiresAt: 100 },
      { id: 'r2', accountId: 'a2', subjectId: 's1', batch: 'B1', expiresAt: 100 },
      { id: 'r3', accountId: 'a2', subjectId: 's2', batch: 'B1', expiresAt: 100 },

      // B2: full 2x2 cycle; r7 expires earlier so expiry can make it unique
      { id: 'r4', accountId: 'a3', subjectId: 's3', batch: 'B2', expiresAt: 200 },
      { id: 'r5', accountId: 'a3', subjectId: 's4', batch: 'B2', expiresAt: 200 },
      { id: 'r6', accountId: 'a4', subjectId: 's3', batch: 'B2', expiresAt: 200 },
      { id: 'r7', accountId: 'a4', subjectId: 's4', batch: 'B2', expiresAt: 120 },

      // B3: forced binding a8-s6 plus a 2x2 alternating cycle on a5/a7
      { id: 'r8', accountId: 'a5', subjectId: 's4', batch: 'B3', expiresAt: 200 },
      { id: 'r9', accountId: 'a5', subjectId: 's5', batch: 'B3', expiresAt: 200 },
      { id: 'r10a', accountId: 'a7', subjectId: 's4', batch: 'B3', expiresAt: 200 },
      { id: 'r10b', accountId: 'a7', subjectId: 's5', batch: 'B3', expiresAt: 200 },
      { id: 'r11a', accountId: 'a8', subjectId: 's6', batch: 'B3', expiresAt: 200 },

      // B4: two accounts, one shared subject -> infeasible
      { id: 'r12', accountId: 'a8', subjectId: 's1', batch: 'B4', expiresAt: 200 },
      { id: 'r13', accountId: 'a7', subjectId: 's1', batch: 'B4', expiresAt: 200 },

      // B5: only a deprecated account participates -> empty
      { id: 'r14', accountId: 'd1', subjectId: 's1', batch: 'B5', expiresAt: 200 },

      // B6: unique while fresh; expiry of r17 makes it infeasible
      { id: 'r15', accountId: 'a9', subjectId: 's7', batch: 'B6', expiresAt: 100 },
      { id: 'r16', accountId: 'a9', subjectId: 's8', batch: 'B6', expiresAt: 100 },
      { id: 'r17', accountId: 'a10', subjectId: 's7', batch: 'B6', expiresAt: 50 },

      // B7: two records back the same edge; r18 expires first but edge survives
      { id: 'r18', accountId: 'a11', subjectId: 's8', batch: 'B7', expiresAt: 100 },
      { id: 'r19', accountId: 'a11', subjectId: 's8', batch: 'B7', expiresAt: 200 },
    ],
  });
}

// An assignment is legal iff every account is covered, subjects are distinct,
// and every used pair is an existing active edge.
function assertLegalAssignment(decision, assignment) {
  assert.equal(assignment.length, decision.leftAccounts.length);
  const edgeLookup = new Map(decision.edges.map((e) => [e.accountId, new Set(e.candidates)]));
  const usedSubjects = new Set();
  for (const { accountId, subjectId } of assignment) {
    assert.ok(edgeLookup.get(accountId)?.has(subjectId), `edge ${accountId}->${subjectId} does not exist`);
    assert.ok(!usedSubjects.has(subjectId), `subject ${subjectId} used twice`);
    usedSubjects.add(subjectId);
  }
}

test('unique batch: every binding is forced and auto-enabled', () => {
  const decision = decideBatch(buildStore(), 'B1', 50);
  assert.equal(decision.status, 'unique');
  assert.deepEqual(decision.autoEnabled.map((b) => [b.accountId, b.subjectId]).sort(), [
    ['a1', 's1'],
    ['a2', 's2'],
  ]);
  assert.equal(decision.alternatives, null);
  assert.deepEqual(decision.unboundAccounts, []);
});

test('ambiguous 4-cycle: no auto-enabled bindings, two legal schemes', () => {
  const decision = decideBatch(buildStore(), 'B2', 50);
  assert.equal(decision.status, 'ambiguous');
  assert.deepEqual(decision.autoEnabled, []);
  const { schemeA, schemeB } = decision.alternatives;
  assertLegalAssignment(decision, schemeA);
  assertLegalAssignment(decision, schemeB);
  assert.notDeepEqual(schemeA, schemeB);
  // The two schemes are the two perfect matchings of the cycle.
  const subjectOf = (scheme, account) => scheme.find((x) => x.accountId === account).subjectId;
  assert.notEqual(subjectOf(schemeA, 'a3'), subjectOf(schemeB, 'a3'));
  assert.notEqual(subjectOf(schemeA, 'a4'), subjectOf(schemeB, 'a4'));
});

test('mixed batch: forced binding auto-enabled and present in both schemes', () => {
  const decision = decideBatch(buildStore(), 'B3', 50);
  assert.equal(decision.status, 'ambiguous');
  assert.deepEqual(
    decision.autoEnabled.map((b) => [b.accountId, b.subjectId, b.recordIds]),
    [['a8', 's6', ['r11a']]],
  );
  const { schemeA, schemeB } = decision.alternatives;
  assertLegalAssignment(decision, schemeA);
  assertLegalAssignment(decision, schemeB);
  for (const scheme of [schemeA, schemeB]) {
    const a8 = scheme.find((x) => x.accountId === 'a8');
    assert.equal(a8.subjectId, 's6');
  }
  const a5A = schemeA.find((x) => x.accountId === 'a5').subjectId;
  const a5B = schemeB.find((x) => x.accountId === 'a5').subjectId;
  assert.notEqual(a5A, a5B);
  assert.ok(['s4', 's5'].includes(a5A) && ['s4', 's5'].includes(a5B));
  // The cycle flips both accounts together.
  const a7A = schemeA.find((x) => x.accountId === 'a7').subjectId;
  const a7B = schemeB.find((x) => x.accountId === 'a7').subjectId;
  assert.notEqual(a7A, a7B);
});

test('infeasible batch reports the unbound account and enables nothing', () => {
  const decision = decideBatch(buildStore(), 'B4', 50);
  assert.equal(decision.status, 'infeasible');
  assert.deepEqual(decision.autoEnabled, []);
  assert.deepEqual(decision.unboundAccounts, ['a8']);
  assert.equal(decision.alternatives, null);
});

test('deprecated-only batch is empty', () => {
  const decision = decideBatch(buildStore(), 'B5', 50);
  assert.equal(decision.status, 'empty');
  assert.deepEqual(decision.leftAccounts, []);
  assert.deepEqual(decision.autoEnabled, []);
});

test('evaluateAll covers every batch in record order', () => {
  const store = buildStore();
  const decisions = evaluateAll(store, 40);
  assert.deepEqual(decisions.map((d) => d.batch), listBatches(store));
  assert.deepEqual(
    decisions.map((d) => d.status),
    ['unique', 'ambiguous', 'ambiguous', 'infeasible', 'empty', 'unique', 'unique'],
  );
});

test('expiry reinterpretation is scoped to the owning batch and reports lost guarantees', () => {
  const store = buildStore();
  const result = evaluateExpiry(store, 'r17', 40);

  assert.equal(result.recordId, 'r17');
  assert.equal(result.batch, 'B6');
  assert.equal(result.alreadyInactive, false);
  assert.equal(result.edgeRemoved, true);

  assert.equal(result.before.status, 'unique');
  assert.deepEqual(
    result.before.autoEnabled.map((b) => `${b.accountId}->${b.subjectId}`).sort(),
    ['a10->s7', 'a9->s8'],
  );
  assert.equal(result.after.status, 'infeasible');
  assert.deepEqual(result.after.autoEnabled, []);
  assert.deepEqual(result.after.unboundAccounts, ['a10']);

  // Both formerly guaranteed bindings lost their backing.
  assert.deepEqual(
    result.guaranteesLost.map((b) => `${b.accountId}->${b.subjectId}`).sort(),
    ['a10->s7', 'a9->s8'],
  );
  const lostA10 = result.guaranteesLost.find((b) => b.accountId === 'a10');
  assert.deepEqual(lostA10.recordIds, ['r17']);

  // Every other batch is returned and identical to a direct decision.
  assert.equal(result.otherBatches.length, listBatches(store).length - 1);
  for (const other of result.otherBatches) {
    assert.notEqual(other.batch, 'B6');
    const direct = decideBatch(store, other.batch, 40);
    assert.deepEqual(other, direct);
  }
});

test('expiry of one edge can turn an ambiguous batch unique without losing guarantees', () => {
  const store = buildStore();
  const result = evaluateExpiry(store, 'r7', 110);
  assert.equal(result.batch, 'B2');
  assert.equal(result.edgeRemoved, true);
  assert.equal(result.before.status, 'ambiguous');
  assert.equal(result.after.status, 'unique');
  assert.deepEqual(result.guaranteesLost, []);
  assert.deepEqual(
    result.after.autoEnabled.map((b) => [b.accountId, b.subjectId]).sort(),
    [['a3', 's4'], ['a4', 's3']],
  );
});

test('expiry boundary: active at expiresAt-1, already inactive at expiresAt', () => {
  const store = buildStore();

  const justBefore = evaluateExpiry(store, 'r17', 49);
  assert.equal(justBefore.alreadyInactive, false);
  assert.equal(justBefore.edgeRemoved, true);
  assert.equal(justBefore.after.status, 'infeasible');

  const atExpiry = evaluateExpiry(store, 'r17', 50);
  assert.equal(atExpiry.alreadyInactive, true);
  assert.equal(atExpiry.edgeRemoved, false);
  assert.deepEqual(atExpiry.after, atExpiry.before);
});

test('redundant record expiry leaves the edge and all guarantees intact', () => {
  const store = buildStore();
  const result = evaluateExpiry(store, 'r18', 90);
  assert.equal(result.alreadyInactive, false);
  assert.equal(result.edgeRemoved, false);
  assert.equal(result.before.status, 'unique');
  assert.equal(result.after.status, 'unique');
  assert.deepEqual(result.guaranteesLost, []);
  // The surviving record still backs the binding.
  assert.deepEqual(result.after.autoEnabled[0].recordIds, ['r19']);
});

test('expiry on an unrelated batch leaves the ambiguous batch untouched', () => {
  const store = buildStore();
  const result = evaluateExpiry(store, 'r18', 90);
  const b2 = result.otherBatches.find((d) => d.batch === 'B2');
  assert.equal(b2.status, 'ambiguous');
  assert.deepEqual(b2.autoEnabled, []);
  assert.notEqual(b2.alternatives, null);
});

test('unknown record expiry throws', () => {
  assert.throws(() => evaluateExpiry(buildStore(), 'nope', 1), /unknown record/);
});
